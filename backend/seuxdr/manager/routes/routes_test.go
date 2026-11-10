package routes_test

// Crash suite for the manager's HTTP surface.
//
// Every route in routes.go is fired at with malformed, empty, oversized,
// wrongly-typed and hostile input. The suite asserts three things for each
// request:
//
//  1. the handler answered with a sane status code (never 2xx for garbage,
//     never a bare 500 produced by gin.Recovery),
//  2. no panic was recovered - gin.Recovery's output is captured and any
//     "[Recovery]" line fails the test naming the route, and
//  3. no Go internals leaked into the body (no "goroutine", no file:line of
//     manager source, no "gorm", no sqlite error text).
//
// Run with `go test -p 1 ./manager/...` like the rest of the manager suite:
// TestMain chdirs into manager/ so certs/ and storage/ resolve.

import (
	"SEUXDR/manager/auth"
	conf "SEUXDR/manager/config"
	"SEUXDR/manager/db"
	"SEUXDR/manager/handlers"
	"SEUXDR/manager/logging"
	"SEUXDR/manager/middlewares"
	"SEUXDR/manager/mtls"
	"SEUXDR/manager/routes"
	"SEUXDR/manager/utils"
	"bytes"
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
	"github.com/golang-jwt/jwt/v5"
	"gorm.io/gorm"
)

// Every route but the agent channel and /api/status now needs a token, so the
// crash suite carries an admin one by default: what it is testing is how the
// handlers behave on hostile input, not the authentication in front of them.
// TestAuthentication in authentication_test.go tests that separately.
const testSecret = "3f1c9a7e5d2b8f4a6c0e2d4b6a8c0e2f4d6b8a0c2e4f6d8b0a2c4e6f8d0b2a4c"

func testVerifier() *auth.Verifier { return auth.NewVerifier(testSecret, true) }

// testToken mints a token the way frontend/lib/jwt.js does.
func testToken(t *testing.T, role string) string {
	t.Helper()
	signed, err := jwt.NewWithClaims(jwt.SigningMethodHS256, jwt.MapClaims{
		"sub":   "507f1f77bcf86cd799439011",
		"email": "tester@example.com",
		"role":  role,
		"exp":   time.Now().Add(time.Hour).Unix(),
	}).SignedString([]byte(testSecret))
	if err != nil {
		t.Fatalf("sign test token: %v", err)
	}
	return signed
}

func TestMain(m *testing.M) {
	// Same trick the other manager packages use: the config and the cert paths
	// are relative to manager/.
	if err := os.Chdir(".."); err != nil {
		fmt.Println("failed to chdir to manager/:", err)
		os.Exit(1)
	}
	gin.SetMode(gin.TestMode)

	// Exercising /api/download/agent makes the download service materialise the
	// mTLS server certificates. manager/mtls's own suite asserts on an empty
	// certs/ directory, and `go test -p 1 ./manager/...` runs it in the same
	// working directory, so anything created here has to be taken away again -
	// but only what this package created.
	cfg := conf.GetConfigFunc()()
	before := certsDirSnapshot(cfg.CERTS.CERT_FOLDER)
	code := m.Run()
	for name := range certsDirSnapshot(cfg.CERTS.CERT_FOLDER) {
		if !before[name] {
			_ = os.Remove(filepath.Join(cfg.CERTS.CERT_FOLDER, name))
		}
	}
	os.Exit(code)
}

// certsDirSnapshot is the set of file names directly inside dir.
func certsDirSnapshot(dir string) certsSet {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return certsSet{}
	}
	out := certsSet{}
	for _, e := range entries {
		if !e.IsDir() {
			out[e.Name()] = true
		}
	}
	return out
}

type certsSet map[string]bool

// syncBuffer collects gin.Recovery's output. gin.Recovery() captures
// gin.DefaultErrorWriter when the middleware is constructed, so this has to be
// installed before InitializeTLSRoutes runs.
type syncBuffer struct {
	mu  sync.Mutex
	buf bytes.Buffer
}

func (s *syncBuffer) Write(p []byte) (int, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.buf.Write(p)
}

func (s *syncBuffer) String() string {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.buf.String()
}

func (s *syncBuffer) Reset() {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.buf.Reset()
}

type harness struct {
	tls    *gin.Engine
	mtls   *gin.Engine
	panics *syncBuffer
	pool   *gorm.DB
	org    db.Organisation
	group  db.Group
	agent  db.Agent
}

func newHarness(t *testing.T) *harness {
	t.Helper()

	dbClient, err := utils.InitTestDb(false)
	if err != nil {
		t.Fatalf("test db: %v", err)
	}
	t.Cleanup(utils.RemoveTestDb)

	org, group, agent, err := utils.CreateOrgGroupAgent(dbClient.DB)
	if err != nil {
		t.Fatalf("seed: %v", err)
	}

	panics := &syncBuffer{}
	prevWriter := gin.DefaultErrorWriter
	gin.DefaultErrorWriter = panics
	t.Cleanup(func() { gin.DefaultErrorWriter = prevWriter })

	logger := logging.NewEULogger("test", "logs/routes_test.log")
	mtlsSvc := mtls.MTLSServiceFactory(dbClient.DB, logger)

	h := handlers.NewHandlersWithMTLS(dbClient.DB, mtlsSvc)
	mw := middlewares.NewMiddleware(dbClient.DB, testVerifier())
	cfg := conf.GetConfigFunc()()

	return &harness{
		tls:    routes.InitializeTLSRoutes(h, mw, cfg),
		mtls:   routes.InitializemTLSRoutes(handlers.NewHandlers(dbClient.DB), mw),
		panics: panics,
		pool:   dbClient.DB,
		org:    org,
		group:  group,
		agent:  agent,
	}
}

// leakMarkers are substrings that must never reach a client.
var leakMarkers = []string{
	"goroutine ",
	"SEUXDR/manager/",
	".go:",
	"gorm.io",
	"no such table",
	"record not found",
	"sql:",
	"/seuxdr/",
	"panic",
}

type probe struct {
	name        string
	method      string
	path        string
	body        string
	contentType string
	headers     map[string]string
	useMTLS     bool
}

type result struct {
	status int
	body   string
}

func (hr *harness) do(t *testing.T, p probe) result {
	t.Helper()
	hr.panics.Reset()

	var rdr *strings.Reader
	if p.body == "" {
		rdr = strings.NewReader("")
	} else {
		rdr = strings.NewReader(p.body)
	}

	req := httptest.NewRequest(p.method, p.path, rdr)
	if p.contentType != "" {
		req.Header.Set("Content-Type", p.contentType)
	} else if p.body != "" {
		req.Header.Set("Content-Type", "application/json")
	}
	for k, v := range p.headers {
		req.Header.Set(k, v)
	}
	if req.Header.Get("Authorization") == "" {
		req.Header.Set("Authorization", "Bearer "+testToken(t, "admin"))
	}

	rec := httptest.NewRecorder()
	engine := hr.tls
	if p.useMTLS {
		engine = hr.mtls
	}
	engine.ServeHTTP(rec, req)

	if rp := hr.panics.String(); strings.Contains(rp, "[Recovery]") || strings.Contains(rp, "panic") {
		t.Errorf("%s: handler panicked\n%s", p.name, rp)
	}

	body := rec.Body.String()
	// A bare 500 with an empty body is gin.Recovery's signature.
	if rec.Code == http.StatusInternalServerError && strings.TrimSpace(body) == "" {
		t.Errorf("%s: empty 500 - handler aborted without a response body", p.name)
	}
	for _, marker := range leakMarkers {
		if strings.Contains(body, marker) {
			t.Errorf("%s: response leaks internals (%q): %s", p.name, marker, truncate(body))
		}
	}
	return result{status: rec.Code, body: body}
}

func truncate(s string) string {
	if len(s) > 300 {
		return s[:300] + "..."
	}
	return s
}

// malformedBodies is the shared body matrix applied to every JSON endpoint.
func malformedBodies() []struct{ name, body, contentType string } {
	huge := `{"name":"` + strings.Repeat("A", 4<<20) + `"}`
	return []struct{ name, body, contentType string }{
		{"absent-body", "", ""},
		{"empty-body", "", "application/json"},
		{"empty-object", `{}`, "application/json"},
		{"json-null", `null`, "application/json"},
		{"json-array", `[]`, "application/json"},
		{"json-string", `"hello"`, "application/json"},
		{"json-number", `1234`, "application/json"},
		{"json-true", `true`, "application/json"},
		{"truncated", `{"name":`, "application/json"},
		{"trailing-garbage", `{"name":"x"}}}}`, "application/json"},
		{"deep-nesting", `{"a":` + strings.Repeat(`{"a":`, 200) + `1` + strings.Repeat(`}`, 200) + `}`, "application/json"},
		{"wrong-content-type", `{"name":"x","code":"y"}`, "text/plain"},
		{"octet-stream", `{"name":"x","code":"y"}`, "application/octet-stream"},
		{"no-content-type", `{"name":"x","code":"y"}`, " "},
		{"null-fields", `{"name":null,"code":null,"org_id":null,"group_id":null,"agent_uuid":null,"email":null,"role":null,"os":null,"arch":null,"query":null}`, "application/json"},
		{"wrong-types", `{"name":1,"code":[],"org_id":"abc","group_id":{"a":1},"agent_uuid":99,"email":false,"role":[],"os":1,"arch":null,"query":"x"}`, "application/json"},
		{"sql-injection", `{"name":"' OR 1=1--","code":"'; DROP TABLE agents;--","agent_uuid":"' UNION SELECT * FROM users--","email":"a'--@b.c","role":"admin'--","org_id":1,"group_id":1}`, "application/json"},
		{"nosql-injection", `{"name":{"$ne":null},"code":{"$gt":""},"org_id":{"$where":"1"},"agent_uuid":{"$regex":".*"}}`, "application/json"},
		{"template-injection", `{"name":"${jndi:ldap://x/a}","code":"{{7*7}}","agent_uuid":"%n%n%n%s","email":"<script>alert(1)</script>@x.y","role":"admin"}`, "application/json"},
		{"path-traversal", `{"name":"../../../../etc/passwd","code":"..\\..\\windows\\system32","agent_uuid":"../../../../etc/shadow","org_id":1,"group_id":1}`, "application/json"},
		{"control-chars", `{"name":"a\u0000b\u0001c\u001f","code":"‮evil","agent_uuid":"x\ry\nz","email":"a\tb@c.d","role":"\u0000admin"}`, "application/json"},
		{"unicode", `{"name":"𝔘𝔫𝔦𝔠𝔬𝔡𝔢 💥 ﷽ 🏳️‍🌈","code":"ＡＤＭＩＮ","agent_uuid":"ⅰⅾ","email":"ẞ@ɢᴍᴀɪʟ.com","role":"ａｄｍｉｎ"}`, "application/json"},
		{"negative-and-overflow", `{"org_id":-1,"group_id":99999999999999999999,"agent_uuid":"-1","size":-1}`, "application/json"},
		{"oversized-4mb", huge, "application/json"},
	}
}

// jsonPOSTRoutes are every body-taking route on the two routers.
func jsonPOSTRoutes() []probe {
	return []probe{
		{name: "POST /api/create/agent", method: http.MethodPost, path: "/api/create/agent"},
		{name: "POST /api/view/alerts", method: http.MethodPost, path: "/api/view/alerts"},
		{name: "POST /api/view/alerts/stats", method: http.MethodPost, path: "/api/view/alerts/stats"},
		{name: "POST /api/orgs", method: http.MethodPost, path: "/api/orgs"},
		{name: "POST /api/create/org", method: http.MethodPost, path: "/api/create/org"},
		{name: "POST /api/create/group", method: http.MethodPost, path: "/api/create/group"},
		{name: "POST /api/view/agents", method: http.MethodPost, path: "/api/view/agents"},
		{name: "POST /api/agent/activate", method: http.MethodPost, path: "/api/agent/activate"},
		{name: "POST /api/agent/deactivate", method: http.MethodPost, path: "/api/agent/deactivate"},
		{name: "POST /api/users", method: http.MethodPost, path: "/api/users"},
		{name: "POST /api/create/user", method: http.MethodPost, path: "/api/create/user"},
		{name: "POST /api/change-password", method: http.MethodPost, path: "/api/change-password"},
		{name: "POST /api/keepalive", method: http.MethodPost, path: "/api/keepalive"},
		{name: "POST /api/login", method: http.MethodPost, path: "/api/login"},
		{name: "POST /api/register", method: http.MethodPost, path: "/api/register"},
		{name: "POST /api/logout", method: http.MethodPost, path: "/api/logout"},
		{name: "PUT /api/update/user/1", method: http.MethodPut, path: "/api/update/user/1"},
		{name: "mTLS POST /api/register", method: http.MethodPost, path: "/api/register", useMTLS: true},
	}
}

// TestMalformedBodies is the body matrix x route matrix sweep.
func TestMalformedBodies(t *testing.T) {
	hr := newHarness(t)

	for _, route := range jsonPOSTRoutes() {
		for _, body := range malformedBodies() {
			p := route
			p.name = route.name + " [" + body.name + "]"
			p.body = body.body
			p.contentType = body.contentType
			res := hr.do(t, p)

			// Garbage must never be accepted as a mutation. The read-only and
			// authentication-disabled stubs legitimately answer 200 to an
			// empty body, so only the mutating routes are checked.
			//
			// Note what is NOT in this list: the injection bodies. A name of
			// "' OR 1=1--" is a legal, if silly, label - every query is
			// parameterised (manager/db/scopes) and SanitizeInput strips the
			// value down to [A-Za-z0-9_] before it reaches a file path, so the
			// right behaviour is to store it verbatim. TestInjectionIsStored
			// below asserts exactly that instead.
			if res.status >= 200 && res.status < 300 && isMutating(route.path) {
				switch body.name {
				case "empty-object", "null-fields", "wrong-types",
					"control-chars", "negative-and-overflow", "oversized-4mb":
					t.Errorf("%s: accepted malformed payload with %d: %s", p.name, res.status, truncate(res.body))
				}
			}
		}
	}
}

// TestInjectionIsStored asserts that SQL/NoSQL metacharacters in a label are
// stored as data rather than executed: the tables survive and the value comes
// back byte-for-byte.
func TestInjectionIsStored(t *testing.T) {
	hr := newHarness(t)

	const evil = `'; DROP TABLE agents;-- /*`
	res := hr.do(t, probe{
		name:   "POST /api/create/org with SQL metacharacters",
		method: http.MethodPost,
		path:   "/api/create/org",
		body:   `{"name":"` + evil + `","code":"INJ"}`,
	})
	if res.status != http.StatusOK {
		t.Fatalf("create org: want 200, got %d: %s", res.status, truncate(res.body))
	}

	var created map[string]any
	if err := json.Unmarshal([]byte(res.body), &created); err != nil {
		t.Fatalf("decode org: %v", err)
	}
	if created["name"] != evil {
		t.Errorf("name was altered in transit: %q", created["name"])
	}

	// The agents table must still be there - i.e. the semicolon was never
	// interpreted as a statement separator.
	if _, err := db.NewAgentRepository(hr.pool).Find(nil); err != nil {
		t.Errorf("agents table no longer queryable after injection attempt: %v", err)
	}
}

func isMutating(path string) bool {
	switch path {
	case "/api/create/org", "/api/create/group", "/api/create/user",
		"/api/create/agent", "/api/agent/activate", "/api/agent/deactivate":
		return true
	}
	return strings.HasPrefix(path, "/api/update/")
}

// TestPathParameters covers traversal, control characters and absent ids in
// the two routes that take a path parameter.
func TestPathParameters(t *testing.T) {
	hr := newHarness(t)

	params := []string{
		"..",
		"..%2f..%2f..%2fetc%2fpasswd",
		"%2e%2e%2f%2e%2e%2fetc%2fshadow",
		"....//....//etc//passwd",
		"%00",
		"a%00b",
		"%27%20OR%20%271%27%3D%271",
		"00000000-0000-0000-0000-000000000000",
		"-1",
		"99999999999999999999999999",
		strings.Repeat("A", 4096),
		"%E2%80%AEevil",
		"CON",
		".%2e/.%2e/manager.yaml",
	}

	for _, param := range params {
		hr.do(t, probe{
			name:   "GET /api/download/raw/" + param,
			method: http.MethodGet,
			path:   "/api/download/raw/" + param,
		})
		hr.do(t, probe{
			name:   "PUT /api/update/user/" + param,
			method: http.MethodPut,
			path:   "/api/update/user/" + param,
			body:   `{"first_name":"A","last_name":"B"}`,
		})
	}
}

// TestQueryParameters hammers /api/download/agent, the only route driven
// entirely by query string.
func TestQueryParameters(t *testing.T) {
	hr := newHarness(t)

	queries := []string{
		"",
		"?arch=",
		"?arch=amd64",
		"?arch=amd64&os=linux",
		"?arch=amd64&os=linux&group_id=abc",
		"?arch=amd64&os=linux&group_id=-1",
		"?arch=amd64&os=linux&group_id=99999999999999999999",
		"?arch=amd64&os=linux&distro=deb&group_id=1",
		"?arch=../../etc/passwd&os=linux&group_id=1",
		"?arch=amd64&os=linux%00&group_id=1",
		"?arch=amd64&os=%27%20OR%201%3D1--&group_id=1",
		"?arch=" + strings.Repeat("A", 8192) + "&os=linux&group_id=1",
		"?arch=amd64&os=linux&group_id=1&group_id=2",
		"?arch=%F0%9F%92%A5&os=%F0%9F%92%A5&group_id=1",
	}

	for _, q := range queries {
		hr.do(t, probe{
			name:   "GET /api/download/agent" + q,
			method: http.MethodGet,
			path:   "/api/download/agent" + q,
		})
	}
}

// TestNoBodyRoutes covers the routes that take neither body nor parameters,
// including hitting them with the wrong verb and with a body they ignore.
func TestNoBodyRoutes(t *testing.T) {
	hr := newHarness(t)

	if res := hr.do(t, probe{name: "GET /api/status", method: http.MethodGet, path: "/api/status"}); res.status != http.StatusOK {
		t.Errorf("GET /api/status: want 200, got %d", res.status)
	}
	if res := hr.do(t, probe{name: "mTLS GET /api/status", method: http.MethodGet, path: "/api/status", useMTLS: true}); res.status != http.StatusOK {
		t.Errorf("mTLS GET /api/status: want 200, got %d", res.status)
	}
	hr.do(t, probe{name: "OPTIONS /api/view-alerts", method: http.MethodOptions, path: "/api/view-alerts"})
	hr.do(t, probe{name: "GET /api/log (no upgrade)", method: http.MethodGet, path: "/api/log"})
	hr.do(t, probe{
		name:    "GET /api/log (bad auth header)",
		method:  http.MethodGet,
		path:    "/api/log",
		headers: map[string]string{"Authorization": "ID ../../etc/passwd", "Content-Type": "application/octet-stream"},
	})
}

// TestMethodMismatch documents the real contract: the dashboard's POST-only
// endpoints 404 on GET. A 404 here is correct behaviour, not a defect - the
// assertion exists so a future route change that silently flips a verb fails
// this test instead of a production dashboard.
func TestMethodMismatch(t *testing.T) {
	hr := newHarness(t)

	postOnly := []string{
		"/api/orgs",
		"/api/view/agents",
		"/api/view/alerts",
		"/api/view/alerts/stats",
		"/api/create/org",
		"/api/create/group",
		"/api/create/agent",
		"/api/keepalive",
	}
	for _, path := range postOnly {
		res := hr.do(t, probe{name: "GET " + path, method: http.MethodGet, path: path})
		if res.status != http.StatusNotFound {
			t.Errorf("GET %s: want 404 (POST-only route), got %d", path, res.status)
		}
	}

	// GET /api/status is the one GET the dashboard can rely on.
	res := hr.do(t, probe{name: "GET /api/status", method: http.MethodGet, path: "/api/status"})
	if res.status != http.StatusOK {
		t.Errorf("GET /api/status: want 200, got %d", res.status)
	}
}

// TestConcurrentRequests fires the whole route table from many goroutines at
// once. sqlite with cache=shared plus gin handlers that share one *gorm.DB is
// the interesting part: a data race or a "database is locked" panic shows up
// here.
func TestConcurrentRequests(t *testing.T) {
	hr := newHarness(t)

	bodies := []string{
		`{}`,
		`null`,
		`{"name":"concurrent","code":"CC"}`,
		`{"query":{"org_id":"1","gte":"now-1d","lte":"now"}}`,
		`{"agent_uuid":"1"}`,
	}
	targets := jsonPOSTRoutes()

	adminHeader := testToken(t, "admin")

	var wg sync.WaitGroup
	for i := 0; i < 64; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			route := targets[i%len(targets)]
			req := httptest.NewRequest(route.method, route.path, strings.NewReader(bodies[i%len(bodies)]))
			req.Header.Set("Content-Type", "application/json")
			req.Header.Set("Authorization", "Bearer "+adminHeader)
			rec := httptest.NewRecorder()
			engine := hr.tls
			if route.useMTLS {
				engine = hr.mtls
			}
			engine.ServeHTTP(rec, req)
			if rec.Code == http.StatusInternalServerError && strings.TrimSpace(rec.Body.String()) == "" {
				t.Errorf("concurrent %s: empty 500 (panic recovered)", route.name)
			}
		}(i)
	}
	wg.Wait()

	if rp := hr.panics.String(); strings.Contains(rp, "[Recovery]") {
		t.Errorf("panic under concurrency:\n%s", rp)
	}

	// Also hammer the read-only GETs concurrently.
	var wg2 sync.WaitGroup
	for i := 0; i < 32; i++ {
		wg2.Add(1)
		go func() {
			defer wg2.Done()
			for _, path := range []string{"/api/status", "/api/download/agent?arch=amd64&os=linux&distro=deb&group_id=1"} {
				req := httptest.NewRequest(http.MethodGet, path, nil)
				req.Header.Set("Authorization", "Bearer "+adminHeader)
				rec := httptest.NewRecorder()
				hr.tls.ServeHTTP(rec, req)
			}
		}()
	}
	wg2.Wait()
}

// TestAgentWithoutGroupDoesNotPanic is the regression test for the nil
// *agent.GroupID dereferences. An agent row with a NULL group_id is legal in
// the schema (the column is nullable and the FK has no ON DELETE clause), and
// /api/view/agents used to dereference it unconditionally.
func TestAgentWithoutGroupDoesNotPanic(t *testing.T) {
	hr := newHarness(t)

	agentRepo := db.NewAgentRepository(hr.pool)
	orphan := db.Agent{Name: "orphan-agent", AgentID: "orphan-uuid", IsActivated: 1}
	if err := agentRepo.Create(&orphan); err != nil {
		t.Fatalf("create orphan agent: %v", err)
	}

	res := hr.do(t, probe{
		name:   "POST /api/view/agents with NULL group_id",
		method: http.MethodPost,
		path:   "/api/view/agents",
		body:   `{}`,
	})
	if res.status != http.StatusOK {
		t.Errorf("POST /api/view/agents: want 200, got %d: %s", res.status, truncate(res.body))
	}

	// The orphan must simply be absent from the group view, not crash it.
	var view []map[string]any
	if err := json.Unmarshal([]byte(res.body), &view); err != nil {
		t.Fatalf("decode view: %v (%s)", err, truncate(res.body))
	}
	for _, row := range view {
		if row["name"] == "orphan-agent" {
			t.Errorf("agent with NULL group_id reported under a group: %v", row)
		}
	}
}

// TestKeepAliveUnknownAgent checks the agent-facing keepalive answers 404 for
// an unknown uuid rather than leaking why.
func TestKeepAliveUnknownAgent(t *testing.T) {
	hr := newHarness(t)

	res := hr.do(t, probe{
		name:   "POST /api/keepalive unknown uuid",
		method: http.MethodPost,
		path:   "/api/keepalive",
		body:   `{"agent_uuid":"does-not-exist","current_version":"1.0.0"}`,
	})
	if res.status != http.StatusNotFound {
		t.Errorf("keepalive unknown agent: want 404, got %d: %s", res.status, truncate(res.body))
	}
}

// TestRegisterRejectsBadCredentials proves the agent registration endpoint
// does not hand out an encryption key for an unknown api/license key, and
// does not echo the keys back in the error.
func TestRegisterRejectsBadCredentials(t *testing.T) {
	hr := newHarness(t)

	for _, body := range []string{
		`{"api_key":"nope","license_key":"nope","name":"a","Metadata":{"os":"linux","os_version":"Debian 12","architecture":"amd64","distro":"deb"}}`,
		fmt.Sprintf(`{"api_key":%q,"license_key":"nope","name":"a","Metadata":{"os":"linux","os_version":"Debian 12","architecture":"amd64","distro":"deb"}}`, hr.org.ApiKey),
		fmt.Sprintf(`{"api_key":"nope","license_key":%q,"name":"a","Metadata":{"os":"linux","os_version":"Debian 12","architecture":"amd64","distro":"deb"}}`, hr.group.LicenseKey),
	} {
		res := hr.do(t, probe{
			name:    "mTLS POST /api/register bad creds",
			method:  http.MethodPost,
			path:    "/api/register",
			body:    body,
			useMTLS: true,
		})
		if res.status == http.StatusOK {
			t.Errorf("register accepted bad credentials: %s", truncate(res.body))
		}
		if strings.Contains(res.body, "encryption_key") {
			t.Errorf("register leaked an encryption key on failure: %s", truncate(res.body))
		}
		if strings.Contains(res.body, hr.org.ApiKey) || strings.Contains(res.body, hr.group.LicenseKey) {
			t.Errorf("register echoed credentials: %s", truncate(res.body))
		}
	}
}
