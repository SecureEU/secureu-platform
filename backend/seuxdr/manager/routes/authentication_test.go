package routes_test

// Authentication suite for the manager's HTTP surface.
//
// routes.go used to install a no-op Authenticate on everything, so all 19
// routes on :8443 - including POST /api/agent/deactivate, which shuts down a
// deployed agent by integer id - answered an anonymous caller. These tests
// assert the three cases of AUTH-CONTRACT.md on the real router: no token,
// bad token, and a valid token without the role the route needs.

import (
	conf "SEUXDR/manager/config"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/golang-jwt/jwt/v5"
)

// clientIP hands every request its own source address. /api/register is rate
// limited (middlewares/ratelimiter.go) at one request per second per IP from a
// package-level cache shared by the whole test binary, so without this the
// sweeps below measure the limiter rather than the authentication.
var clientSeq atomic.Uint32

func clientIP() string {
	n := clientSeq.Add(1)
	return fmt.Sprintf("198.51.100.%d:%d", n%250+1, 40000+n%20000)
}

// policy is what each route requires. Every route the engine serves has to
// appear here (TestEveryRouteIsClassified), so a new route cannot be added
// without a deliberate decision about its authentication.
type policy int

const (
	// exempt: the agent protocol and liveness. These carry their own
	// credential (api_key/license_key via CheckCredentials) or none at all.
	exempt policy = iota
	// token: any valid dashboard token.
	token
	// adminOnly: a valid token whose role is admin.
	adminOnly
)

type routePolicy struct {
	method string
	path   string
	url    string // a path a request can actually be made to
	policy policy
}

// tlsPolicies classifies every route InitializeTLSRoutes registers.
// /api/certs/server-ca.crt is conditional on cfg.USE_SYSTEM_CA, so the list
// follows the same condition rather than assuming this checkout's config.
func tlsPolicies() []routePolicy {
	policies := []routePolicy{
		// Agent protocol and liveness - no user token, by design.
		{http.MethodPost, "/api/keepalive", "/api/keepalive", exempt},
		{http.MethodGet, "/api/download/raw/:agentUUID", "/api/download/raw/some-uuid", exempt},
		{http.MethodGet, "/api/log", "/api/log", exempt},
		{http.MethodGet, "/api/status", "/api/status", exempt},
		{http.MethodOptions, "/api/view-alerts", "/api/view-alerts", exempt},

		// Dashboard reads.
		{http.MethodPost, "/api/orgs", "/api/orgs", token},
		{http.MethodPost, "/api/view/agents", "/api/view/agents", token},
		{http.MethodPost, "/api/view/alerts", "/api/view/alerts", token},
		{http.MethodPost, "/api/view/alerts/stats", "/api/view/alerts/stats", token},
		{http.MethodPost, "/api/users", "/api/users", token},
		{http.MethodGet, "/api/download/agent", "/api/download/agent?arch=amd64&os=linux&distro=deb&group_id=1", token},
		{http.MethodPost, "/api/change-password", "/api/change-password", token},
		{http.MethodPost, "/api/login", "/api/login", token},
		{http.MethodPost, "/api/logout", "/api/logout", token},

		// Writes.
		{http.MethodPost, "/api/create/org", "/api/create/org", adminOnly},
		{http.MethodPost, "/api/create/group", "/api/create/group", adminOnly},
		{http.MethodPost, "/api/create/agent", "/api/create/agent", adminOnly},
		{http.MethodPost, "/api/agent/activate", "/api/agent/activate", adminOnly},
		{http.MethodPost, "/api/agent/deactivate", "/api/agent/deactivate", adminOnly},
		{http.MethodPost, "/api/create/user", "/api/create/user", adminOnly},
		{http.MethodPost, "/api/register", "/api/register", adminOnly},
		{http.MethodPut, "/api/update/user/:user_id", "/api/update/user/1", adminOnly},
	}

	if !conf.GetConfigFunc()().USE_SYSTEM_CA {
		policies = append(policies, routePolicy{
			http.MethodGet, "/api/certs/server-ca.crt", "/api/certs/server-ca.crt", exempt,
		})
	}
	return policies
}

func request(t *testing.T, hr *harness, p routePolicy, header string) (int, map[string]string) {
	t.Helper()
	req := httptest.NewRequest(p.method, p.url, strings.NewReader(`{}`))
	req.RemoteAddr = clientIP()
	req.Header.Set("Content-Type", "application/json")
	if header != "" {
		req.Header.Set("Authorization", header)
	}
	rec := httptest.NewRecorder()
	hr.tls.ServeHTTP(rec, req)

	body := map[string]string{}
	_ = json.Unmarshal(rec.Body.Bytes(), &body)
	return rec.Code, body
}

func TestEveryProtectedRouteNeedsAToken(t *testing.T) {
	hr := newHarness(t)

	badTokens := []struct {
		name    string
		header  string
		message string
	}{
		{"no header", "", "authentication required"},
		{"not a bearer header", "Basic dXNlcjpwYXNz", "invalid or expired token"},
		{"garbage", "Bearer not.a.jwt", "invalid or expired token"},
		{"wrong secret", "Bearer " + signWith(t, "an-attackers-own-secret", "HS256", "admin", time.Hour), "invalid or expired token"},
		{"alg none", "Bearer " + algNone(t), "invalid or expired token"},
		{"alg HS512", "Bearer " + signWith(t, testSecret, "HS512", "admin", time.Hour), "invalid or expired token"},
		{"expired", "Bearer " + signWith(t, testSecret, "HS256", "admin", -time.Second), "invalid or expired token"},
	}

	for _, p := range tlsPolicies() {
		for _, bad := range badTokens {
			name := p.method + " " + p.path + " [" + bad.name + "]"
			status, body := request(t, hr, p, bad.header)

			if p.policy == exempt {
				if status == http.StatusUnauthorized {
					t.Errorf("%s: 401 on an exempt route - this would break the agent fleet or the health probe", name)
				}
				continue
			}
			if status != http.StatusUnauthorized {
				t.Errorf("%s: status = %d, want 401", name, status)
				continue
			}
			if body["error"] != bad.message {
				t.Errorf("%s: error = %q, want %q", name, body["error"], bad.message)
			}
			if len(body) != 1 {
				t.Errorf("%s: body carries more than the error field: %v", name, body)
			}
		}
	}
}

func TestDestructiveRoutesRequireAdmin(t *testing.T) {
	hr := newHarness(t)
	user := "Bearer " + testToken(t, "user")
	admin := "Bearer " + testToken(t, "admin")

	for _, p := range tlsPolicies() {
		if p.policy != adminOnly {
			continue
		}
		name := p.method + " " + p.path

		status, body := request(t, hr, p, user)
		if status != http.StatusForbidden {
			t.Errorf("%s with a non-admin token: status = %d, want 403", name, status)
		}
		if body["error"] != "insufficient permissions" {
			t.Errorf("%s: error = %q, want %q", name, body["error"], "insufficient permissions")
		}
		if strings.Contains(body["error"], "Missing permissions") {
			t.Errorf("%s: the rbac message leaked to the caller: %v", name, body)
		}

		// The admin token must get past both gates. What the handler then
		// answers for an empty body is the crash suite's business, not this
		// one's - all that matters here is that it is not an auth refusal.
		if status, _ := request(t, hr, p, admin); status == http.StatusUnauthorized || status == http.StatusForbidden {
			t.Errorf("%s with an admin token: status = %d, want the handler to run", name, status)
		}
	}
}

func TestNonAdminTokenReachesTheReadRoutes(t *testing.T) {
	hr := newHarness(t)
	user := "Bearer " + testToken(t, "user")

	for _, p := range tlsPolicies() {
		if p.policy != token {
			continue
		}
		if status, _ := request(t, hr, p, user); status == http.StatusUnauthorized || status == http.StatusForbidden {
			t.Errorf("%s %s with a valid non-admin token: status = %d, want the handler to run", p.method, p.path, status)
		}
	}
}

// TestEveryRouteIsClassified walks the engine's own route table, so a route
// added to routes.go without a line in tlsPolicies fails here instead of
// shipping unclassified.
func TestEveryRouteIsClassified(t *testing.T) {
	hr := newHarness(t)

	classified := map[string]bool{}
	for _, p := range tlsPolicies() {
		classified[p.method+" "+p.path] = true
	}

	for _, r := range hr.tls.Routes() {
		key := r.Method + " " + r.Path
		if !classified[key] {
			t.Errorf("route %s is served but not classified in tlsPolicies - decide whether it needs a token", key)
		}
		delete(classified, key)
	}
	for key := range classified {
		t.Errorf("tlsPolicies lists %s, which the router no longer serves", key)
	}
}

// The registration router on :8081 is the agent enrolment path and carries no
// user token at all.
func TestMTLSRouterIsAgentOnly(t *testing.T) {
	hr := newHarness(t)

	want := map[string]bool{
		"POST /api/register": true,
		"GET /api/status":    true,
	}
	for _, r := range hr.mtls.Routes() {
		key := r.Method + " " + r.Path
		if !want[key] {
			t.Errorf("the mTLS registration router now serves %s; it must stay the agent enrolment surface", key)
		}
		delete(want, key)
	}
	for key := range want {
		t.Errorf("the mTLS registration router no longer serves %s", key)
	}

	req := httptest.NewRequest(http.MethodPost, "/api/register", strings.NewReader(`{}`))
	req.RemoteAddr = clientIP()
	req.Header.Set("Content-Type", "application/json")
	rec := httptest.NewRecorder()
	hr.mtls.ServeHTTP(rec, req)
	if rec.Code == http.StatusUnauthorized {
		t.Error("agent registration now answers 401: every deployed agent would fail to enrol")
	}
}

// TestCORSNeverWildcards - the dashboard sends a bearer token on every
// request, so a wildcard or echoed origin hands that token to any page the
// user visits.
func TestCORSNeverWildcards(t *testing.T) {
	hr := newHarness(t)

	for name, engine := range map[string]http.Handler{"tls": hr.tls, "mtls": hr.mtls} {
		req := httptest.NewRequest(http.MethodGet, "/api/status", nil)
		req.Header.Set("Origin", "https://evil.example.com")
		rec := httptest.NewRecorder()
		engine.ServeHTTP(rec, req)

		if origin := rec.Header().Get("Access-Control-Allow-Origin"); origin == "*" || origin == "https://evil.example.com" {
			t.Errorf("%s router: Access-Control-Allow-Origin = %q for an unlisted origin", name, origin)
		}
		if rec.Header().Get("Access-Control-Allow-Credentials") == "true" {
			t.Errorf("%s router: Access-Control-Allow-Credentials must not be set", name)
		}
	}
}

func signWith(t *testing.T, secret, alg, role string, exp time.Duration) string {
	t.Helper()
	method := jwt.GetSigningMethod(alg)
	if method == nil {
		t.Fatalf("unknown signing method %q", alg)
	}
	signed, err := jwt.NewWithClaims(method, jwt.MapClaims{
		"sub": "507f1f77bcf86cd799439011", "email": "someone@example.com",
		"role": role, "exp": time.Now().Add(exp).Unix(),
	}).SignedString([]byte(secret))
	if err != nil {
		t.Fatalf("sign: %v", err)
	}
	return signed
}

func algNone(t *testing.T) string {
	t.Helper()
	signed, err := jwt.NewWithClaims(jwt.SigningMethodNone, jwt.MapClaims{
		"sub": "1", "role": "admin", "exp": time.Now().Add(time.Hour).Unix(),
	}).SignedString(jwt.UnsafeAllowNoneSignatureType)
	if err != nil {
		t.Fatalf("build alg:none token: %v", err)
	}
	return signed
}
