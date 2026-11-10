package routes_test

// Crash suite and happy-path proof for the agent channel (GET /api/log).
//
// This is the surface an agent talks to after registration, and the only one
// that handles attacker-controlled binary. The tests cover the credential
// checks on the upgrade, hostile frames once the socket is open, concurrent
// agents, and - as the regression for the pipeline itself - that a correctly
// encrypted log line lands in the log deposit directory.

import (
	conf "SEUXDR/manager/config"
	"SEUXDR/manager/db"
	"SEUXDR/manager/handlers"
	"SEUXDR/manager/helpers"
	"SEUXDR/manager/logging"
	"SEUXDR/manager/middlewares"
	"SEUXDR/manager/mtls"
	"SEUXDR/manager/routes"
	"SEUXDR/manager/utils"
	"crypto/rand"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/gin-gonic/gin"
	"github.com/gorilla/websocket"
)

type wsHarness struct {
	server *httptest.Server
	panics *syncBuffer
	org    db.Organisation
	group  db.Group
	agent  db.Agent
	aesKey []byte
	cfg    conf.Configuration
}

func newWSHarness(t *testing.T) *wsHarness {
	t.Helper()

	dbClient, err := utils.InitTestDb(false)
	if err != nil {
		t.Fatalf("test db: %v", err)
	}
	t.Cleanup(utils.RemoveTestDb)

	cfg := conf.GetConfigFunc()()

	// The websocket service builds its encryption service from the configured
	// KEK paths, so the key pair has to exist on disk. Same pattern as
	// agentauthenticationservice's test.
	if err := os.MkdirAll(cfg.CERTS.CERT_FOLDER, 0o755); err != nil {
		t.Fatalf("certs dir: %v", err)
	}
	prvKey := cfg.CERTS.KEKS.PRIVATE_KEY
	pubKey := cfg.CERTS.KEKS.PUBLIC_KEY
	if err := utils.GeneratePrivateAndPublicKeyCertificate(prvKey, pubKey); err != nil {
		t.Fatalf("generate KEK: %v", err)
	}
	t.Cleanup(func() { _ = helpers.DeleteFiles([]string{prvKey, pubKey}) })

	logger := logging.NewEULogger("routes-ws-test", "logs/routes_ws_test.log")

	org, group, agent, aesKey, err := utils.CreateOrgGroupAgentWithEncryption(dbClient.DB, prvKey, pubKey, logger)
	if err != nil {
		t.Fatalf("seed: %v", err)
	}
	// fetchEncryptionKey refuses a deactivated agent.
	agent.IsActivated = 1
	if err := db.NewAgentRepository(dbClient.DB).Save(&agent); err != nil {
		t.Fatalf("activate agent: %v", err)
	}

	panics := &syncBuffer{}
	prevWriter := gin.DefaultErrorWriter
	gin.DefaultErrorWriter = panics
	t.Cleanup(func() { gin.DefaultErrorWriter = prevWriter })

	mtlsSvc := mtls.MTLSServiceFactory(dbClient.DB, logger)
	h := handlers.NewHandlersWithMTLS(dbClient.DB, mtlsSvc)
	mw := middlewares.NewMiddleware(dbClient.DB, testVerifier())
	router := routes.InitializeTLSRoutes(h, mw, cfg)

	srv := httptest.NewServer(router)
	t.Cleanup(srv.Close)

	return &wsHarness{
		server: srv,
		panics: panics,
		org:    org,
		group:  group,
		agent:  agent,
		aesKey: aesKey,
		cfg:    cfg,
	}
}

func (w *wsHarness) wsURL() string {
	return "ws" + strings.TrimPrefix(w.server.URL, "http") + "/api/log"
}

func (w *wsHarness) dial(t *testing.T, contentType, authorization string) (*websocket.Conn, *http.Response, error) {
	t.Helper()
	h := http.Header{}
	if contentType != "" {
		h.Set("Content-Type", contentType)
	}
	if authorization != "" {
		h.Set("Authorization", authorization)
	}
	d := websocket.Dialer{HandshakeTimeout: 10 * time.Second}
	return d.Dial(w.wsURL(), h)
}

// readError returns the first message the manager pushes back, or "" if the
// socket stays quiet.
func readError(conn *websocket.Conn) string {
	_ = conn.SetReadDeadline(time.Now().Add(2 * time.Second))
	_, msg, err := conn.ReadMessage()
	if err != nil {
		return ""
	}
	return string(msg)
}

func (w *wsHarness) assertNoPanic(t *testing.T, label string) {
	t.Helper()
	if out := w.panics.String(); strings.Contains(out, "[Recovery]") {
		t.Errorf("%s: handler panicked\n%s", label, out)
	}
}

// TestWSUpgradeCredentials covers the Authorization/Content-Type checks on the
// upgrade. Every case must be refused with a message that says nothing about
// the manager's internals, and the process must survive.
func TestWSUpgradeCredentials(t *testing.T) {
	hr := newWSHarness(t)

	cases := []struct {
		name          string
		contentType   string
		authorization string
	}{
		{"no headers at all", "", ""},
		{"right content type, no authorization", "application/octet-stream", ""},
		{"right content type, empty ID", "application/octet-stream", "ID "},
		{"right content type, ID only", "application/octet-stream", "ID"},
		{"non-numeric id", "application/octet-stream", "ID abc"},
		{"negative id", "application/octet-stream", "ID -1"},
		{"zero id", "application/octet-stream", "ID 0"},
		{"overflowing id", "application/octet-stream", "ID 99999999999999999999"},
		{"path traversal id", "application/octet-stream", "ID ../../etc/passwd"},
		{"sql in id", "application/octet-stream", "ID 1 OR 1=1"},
		{"nul in id", "application/octet-stream", "ID 1\x00"},
		{"unknown agent id", "application/octet-stream", "ID 999999"},
		{"bearer instead of ID", "application/octet-stream", "Bearer deadbeef"},
		{"wrong content type", "application/json", fmt.Sprintf("ID %d", 1)},
		{"missing content type", "", "ID 1"},
		{"oversized header", "application/octet-stream", "ID " + strings.Repeat("9", 4096)},
	}

	for _, tc := range cases {
		hr.panics.Reset()
		conn, resp, err := hr.dial(t, tc.contentType, tc.authorization)
		if err != nil {
			// A refused upgrade is a perfectly good outcome.
			if resp != nil && resp.StatusCode >= 500 {
				t.Errorf("%s: upgrade failed with %d", tc.name, resp.StatusCode)
			}
			hr.assertNoPanic(t, tc.name)
			continue
		}

		msg := readError(conn)
		if msg == "" {
			t.Errorf("%s: connection accepted without an error message", tc.name)
		}
		for _, marker := range leakMarkers {
			if strings.Contains(msg, marker) {
				t.Errorf("%s: rejection leaks internals (%q): %s", tc.name, marker, msg)
			}
		}
		conn.Close()
		hr.assertNoPanic(t, tc.name)
	}
}

// TestWSHostileFrames opens an authenticated socket and feeds it everything
// that is not a valid encrypted LogPayload.
func TestWSHostileFrames(t *testing.T) {
	hr := newWSHarness(t)

	conn, _, err := hr.dial(t, "application/octet-stream", fmt.Sprintf("ID %d", hr.agent.ID))
	if err != nil {
		t.Fatalf("dial: %v", err)
	}
	defer conn.Close()

	bigRandom := make([]byte, 512<<10)
	_, _ = rand.Read(bigRandom)

	frames := []struct {
		name string
		kind int
		data []byte
	}{
		{"empty binary frame", websocket.BinaryMessage, []byte{}},
		{"single byte", websocket.BinaryMessage, []byte{0x00}},
		{"shorter than the GCM nonce", websocket.BinaryMessage, []byte{1, 2, 3, 4, 5}},
		{"random bytes", websocket.BinaryMessage, func() []byte { b := make([]byte, 64); _, _ = rand.Read(b); return b }()},
		{"half a megabyte of noise", websocket.BinaryMessage, bigRandom},
		{"plain text frame", websocket.TextMessage, []byte("hello")},
		{"bare json null", websocket.TextMessage, []byte(`null`)},
		{"empty json object", websocket.TextMessage, []byte(`{}`)},
		{"json array", websocket.TextMessage, []byte(`[]`)},
		{"json number", websocket.TextMessage, []byte(`1`)},
		{"truncated json", websocket.TextMessage, []byte(`{"type":`)},
		{"unknown message type", websocket.TextMessage, []byte(`{"type":"../../etc/passwd","payload":{}}`)},
		{"log type, null payload", websocket.TextMessage, []byte(`{"type":"log","payload":null}`)},
		{"log type, string payload", websocket.TextMessage, []byte(`{"type":"log","payload":"x"}`)},
		{"command result, null payload", websocket.TextMessage, []byte(`{"type":"command_result","payload":null}`)},
		{"command result, wrong types", websocket.TextMessage, []byte(`{"type":"command_result","payload":{"command_id":1,"agent_uuid":[],"success":"yes"}}`)},
		{"heartbeat", websocket.TextMessage, []byte(`{"type":"heartbeat","payload":{}}`)},
		{"control characters in type", websocket.TextMessage, []byte("{\"type\":\"lo\\u0000g\",\"payload\":{}}")},
		{"deeply nested payload", websocket.TextMessage, []byte(`{"type":"log","payload":` + strings.Repeat(`[`, 500) + strings.Repeat(`]`, 500) + `}`)},
	}

	for _, f := range frames {
		hr.panics.Reset()
		_ = conn.SetWriteDeadline(time.Now().Add(5 * time.Second))
		if err := conn.WriteMessage(f.kind, f.data); err != nil {
			// The manager may have closed the socket on a previous frame;
			// reopen and carry on so one early close does not mask the rest.
			t.Logf("%s: write failed (%v), reconnecting", f.name, err)
			conn.Close()
			conn, _, err = hr.dial(t, "application/octet-stream", fmt.Sprintf("ID %d", hr.agent.ID))
			if err != nil {
				t.Fatalf("%s: could not reconnect, the manager may be wedged: %v", f.name, err)
			}
			continue
		}
		msg := readError(conn)
		for _, marker := range leakMarkers {
			if strings.Contains(msg, marker) {
				t.Errorf("%s: response leaks internals (%q): %s", f.name, marker, msg)
			}
		}
		hr.assertNoPanic(t, f.name)
	}

	// The whole point: the manager is still answering after all of that.
	res, err := http.Get(hr.server.URL + "/api/status")
	if err != nil {
		t.Fatalf("manager stopped answering after hostile frames: %v", err)
	}
	defer res.Body.Close()
	if res.StatusCode != http.StatusOK {
		t.Errorf("GET /api/status after hostile frames: want 200, got %d", res.StatusCode)
	}
}

// TestWSEncryptedLogIsDeposited is the manager-side happy path: an agent's
// encrypted log line must reach the log deposit directory Wazuh watches.
func TestWSEncryptedLogIsDeposited(t *testing.T) {
	hr := newWSHarness(t)

	conn, _, err := hr.dial(t, "application/octet-stream", fmt.Sprintf("ID %d", hr.agent.ID))
	if err != nil {
		t.Fatalf("dial: %v", err)
	}
	defer conn.Close()

	line := fmt.Sprintf("Nov  9 00:00:00 probe sshd[1]: Failed password for invalid user probe from 203.0.113.9 port 2222 ssh2 [group_id=%d] [org_id=%d]", hr.group.ID, hr.org.ID)
	payload := helpers.LogPayload{
		GroupID:    int(hr.group.ID),
		AgentUUID:  hr.agent.AgentID,
		LicenseKey: hr.group.LicenseKey,
		ApiKey:     hr.org.ApiKey,
		LogEntry: helpers.LogEntry{
			FilePath:  "/var/log/auth.log",
			Line:      line,
			Timestamp: time.Now().UTC(),
		},
	}
	frame, err := utils.MockEncryptedPayload(hr.aesKey, payload)
	if err != nil {
		t.Fatalf("encrypt: %v", err)
	}

	_ = conn.SetWriteDeadline(time.Now().Add(5 * time.Second))
	if err := conn.WriteMessage(websocket.BinaryMessage, frame); err != nil {
		t.Fatalf("write: %v", err)
	}
	if msg := readError(conn); msg != "" {
		t.Fatalf("manager rejected a valid encrypted log: %s", msg)
	}

	deposit := filepath.Join(hr.cfg.LOG_DEPOSIT, fmt.Sprintf("%s-%s.log", hr.agent.AgentID, time.Now().UTC().Format("02-01-2006")))
	t.Cleanup(func() { _ = os.Remove(deposit) })

	contents, err := os.ReadFile(deposit)
	if err != nil {
		t.Fatalf("log was not deposited at %s: %v", deposit, err)
	}
	if !strings.Contains(string(contents), line) {
		t.Errorf("deposited file does not contain the log line:\n%s", contents)
	}
}

// TestWSWrongCredentialsInPayload proves an agent cannot post a log under
// another tenant's identity: the api/license keys inside the encrypted payload
// are checked against the group, not taken on trust.
func TestWSWrongCredentialsInPayload(t *testing.T) {
	hr := newWSHarness(t)

	conn, _, err := hr.dial(t, "application/octet-stream", fmt.Sprintf("ID %d", hr.agent.ID))
	if err != nil {
		t.Fatalf("dial: %v", err)
	}
	defer conn.Close()

	bad := []struct {
		name    string
		payload helpers.LogPayload
	}{
		{"wrong api key", helpers.LogPayload{GroupID: int(hr.group.ID), AgentUUID: hr.agent.AgentID, LicenseKey: hr.group.LicenseKey, ApiKey: "not-the-api-key"}},
		{"wrong license key", helpers.LogPayload{GroupID: int(hr.group.ID), AgentUUID: hr.agent.AgentID, LicenseKey: "not-the-license-key", ApiKey: hr.org.ApiKey}},
		{"wrong group id", helpers.LogPayload{GroupID: int(hr.group.ID) + 1000, AgentUUID: hr.agent.AgentID, LicenseKey: hr.group.LicenseKey, ApiKey: hr.org.ApiKey}},
		{"unknown agent uuid", helpers.LogPayload{GroupID: int(hr.group.ID), AgentUUID: "00000000-0000-0000-0000-000000000000", LicenseKey: hr.group.LicenseKey, ApiKey: hr.org.ApiKey}},
		{"empty credentials", helpers.LogPayload{GroupID: int(hr.group.ID), AgentUUID: hr.agent.AgentID}},
	}

	for _, b := range bad {
		hr.panics.Reset()
		p := b.payload
		p.LogEntry = helpers.LogEntry{FilePath: "/var/log/auth.log", Line: "forged " + b.name, Timestamp: time.Now().UTC()}
		frame, err := utils.MockEncryptedPayload(hr.aesKey, p)
		if err != nil {
			t.Fatalf("%s: encrypt: %v", b.name, err)
		}
		_ = conn.SetWriteDeadline(time.Now().Add(5 * time.Second))
		if err := conn.WriteMessage(websocket.BinaryMessage, frame); err != nil {
			t.Fatalf("%s: write: %v", b.name, err)
		}
		msg := readError(conn)
		if msg == "" {
			t.Errorf("%s: forged credentials were accepted", b.name)
		}
		var decoded map[string]any
		if err := json.Unmarshal([]byte(msg), &decoded); err == nil {
			if s, ok := decoded["error"].(string); ok && strings.Contains(s, hr.org.ApiKey) {
				t.Errorf("%s: rejection echoed the api key", b.name)
			}
		}
		hr.assertNoPanic(t, b.name)
	}
}

// TestWSConcurrentAgents opens many sockets at once. Each connection builds
// its own websocketService, but they share one *gorm.DB and one log deposit
// directory.
func TestWSConcurrentAgents(t *testing.T) {
	hr := newWSHarness(t)

	var wg sync.WaitGroup
	for i := 0; i < 16; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			conn, _, err := hr.dial(t, "application/octet-stream", fmt.Sprintf("ID %d", hr.agent.ID))
			if err != nil {
				return
			}
			defer conn.Close()

			payload := helpers.LogPayload{
				GroupID:    int(hr.group.ID),
				AgentUUID:  hr.agent.AgentID,
				LicenseKey: hr.group.LicenseKey,
				ApiKey:     hr.org.ApiKey,
				LogEntry: helpers.LogEntry{
					FilePath:  "/var/log/auth.log",
					Line:      fmt.Sprintf("concurrent probe %d [group_id=%d] [org_id=%d]", i, hr.group.ID, hr.org.ID),
					Timestamp: time.Now().UTC(),
				},
			}
			frame, err := utils.MockEncryptedPayload(hr.aesKey, payload)
			if err != nil {
				return
			}
			_ = conn.SetWriteDeadline(time.Now().Add(10 * time.Second))
			_ = conn.WriteMessage(websocket.BinaryMessage, frame)
			readError(conn)
		}(i)
	}
	wg.Wait()

	hr.assertNoPanic(t, "concurrent agents")

	deposit := filepath.Join(hr.cfg.LOG_DEPOSIT, fmt.Sprintf("%s-%s.log", hr.agent.AgentID, time.Now().UTC().Format("02-01-2006")))
	t.Cleanup(func() { _ = os.Remove(deposit) })

	res, err := http.Get(hr.server.URL + "/api/status")
	if err != nil {
		t.Fatalf("manager stopped answering after concurrent agents: %v", err)
	}
	defer res.Body.Close()
	if res.StatusCode != http.StatusOK {
		t.Errorf("GET /api/status after concurrent agents: want 200, got %d", res.StatusCode)
	}
}
