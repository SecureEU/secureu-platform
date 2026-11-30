package middlewares

import (
	"SEUXDR/manager/auth"
	"SEUXDR/manager/rbac"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/gin-gonic/gin"
	"github.com/golang-jwt/jwt/v5"
)

const testSecret = "b2d4f6a8c0e2d4b6a8c0e2f4d6b8a0c2e4f6d8b0a2c4e6f8d0b2a4c6e8f0d2b4"

func init() { gin.SetMode(gin.TestMode) }

func mint(t *testing.T, secret, alg, role string, exp time.Duration) string {
	t.Helper()
	method := jwt.GetSigningMethod(alg)
	if method == nil {
		t.Fatalf("unknown signing method %q", alg)
	}
	signed, err := jwt.NewWithClaims(method, jwt.MapClaims{
		"sub":   "507f1f77bcf86cd799439011",
		"email": "someone@example.com",
		"role":  role,
		"exp":   time.Now().Add(exp).Unix(),
	}).SignedString([]byte(secret))
	if err != nil {
		t.Fatalf("sign: %v", err)
	}
	return signed
}

func noneToken(t *testing.T) string {
	t.Helper()
	signed, err := jwt.NewWithClaims(jwt.SigningMethodNone, jwt.MapClaims{
		"sub": "1", "role": "admin", "exp": time.Now().Add(time.Hour).Unix(),
	}).SignedString(jwt.UnsafeAllowNoneSignatureType)
	if err != nil {
		t.Fatalf("build alg:none token: %v", err)
	}
	return signed
}

// engine is a two-route stand-in for the real router: one route needing only
// a token, one needing admin, both recording whether the handler ran.
func engine(m *Middleware, ran *bool) *gin.Engine {
	r := gin.New()
	handler := func(c *gin.Context) {
		*ran = true
		c.JSON(http.StatusOK, gin.H{"ok": true})
	}
	authed := r.Group("")
	authed.Use(m.Authenticate)
	authed.POST("/read", handler)
	authed.POST("/destroy", m.RequireAdmin(rbac.ScopeAgentDisable), handler)
	return r
}

type outcome struct {
	status int
	body   map[string]string
	ran    bool
}

func call(t *testing.T, m *Middleware, path, header string) outcome {
	t.Helper()
	ran := false
	req := httptest.NewRequest(http.MethodPost, path, strings.NewReader(`{}`))
	req.Header.Set("Content-Type", "application/json")
	if header != "" {
		req.Header.Set("Authorization", header)
	}
	rec := httptest.NewRecorder()
	engine(m, &ran).ServeHTTP(rec, req)

	body := map[string]string{}
	_ = json.Unmarshal(rec.Body.Bytes(), &body)
	return outcome{status: rec.Code, body: body, ran: ran}
}

func TestAuthenticate(t *testing.T) {
	m := NewMiddleware(nil, auth.NewVerifier(testSecret, true))

	cases := []struct {
		name    string
		header  string
		status  int
		message string
	}{
		{"no header", "", http.StatusUnauthorized, "authentication required"},
		{"not a bearer header", "Basic dXNlcjpwYXNz", http.StatusUnauthorized, "invalid or expired token"},
		{"bearer with no token", "Bearer ", http.StatusUnauthorized, "invalid or expired token"},
		{"token without the scheme", mint(t, testSecret, "HS256", "admin", time.Hour), http.StatusUnauthorized, "invalid or expired token"},
		{"garbage", "Bearer not.a.jwt", http.StatusUnauthorized, "invalid or expired token"},
		{"wrong secret", "Bearer " + mint(t, "an-attackers-own-secret", "HS256", "admin", time.Hour), http.StatusUnauthorized, "invalid or expired token"},
		{"alg none", "Bearer " + noneToken(t), http.StatusUnauthorized, "invalid or expired token"},
		{"alg HS512", "Bearer " + mint(t, testSecret, "HS512", "admin", time.Hour), http.StatusUnauthorized, "invalid or expired token"},
		{"expired", "Bearer " + mint(t, testSecret, "HS256", "admin", -time.Second), http.StatusUnauthorized, "invalid or expired token"},
	}

	for _, tc := range cases {
		for _, path := range []string{"/read", "/destroy"} {
			t.Run(tc.name+" "+path, func(t *testing.T) {
				got := call(t, m, path, tc.header)
				if got.status != tc.status {
					t.Fatalf("status = %d, want %d (body %v)", got.status, tc.status, got.body)
				}
				if got.body["error"] != tc.message {
					t.Errorf("error = %q, want %q", got.body["error"], tc.message)
				}
				if len(got.body) != 1 {
					t.Errorf("body carries more than the error field: %v", got.body)
				}
				if got.ran {
					t.Error("the handler ran despite the rejection")
				}
			})
		}
	}
}

func TestRequireAdmin(t *testing.T) {
	m := NewMiddleware(nil, auth.NewVerifier(testSecret, true))

	// A valid non-admin token reads, but does not destroy.
	user := "Bearer " + mint(t, testSecret, "HS256", "user", time.Hour)
	if got := call(t, m, "/read", user); got.status != http.StatusOK || !got.ran {
		t.Errorf("non-admin on a read route: status = %d, ran = %v, want 200 and the handler to run", got.status, got.ran)
	}
	got := call(t, m, "/destroy", user)
	if got.status != http.StatusForbidden {
		t.Errorf("non-admin on a destructive route: status = %d, want 403", got.status)
	}
	if got.body["error"] != "insufficient permissions" {
		t.Errorf("error = %q, want %q", got.body["error"], "insufficient permissions")
	}
	if got.ran {
		t.Error("the handler ran for a non-admin caller")
	}
	// The rbac message names the missing scopes; it is for the log only.
	if strings.Contains(strings.Join(valuesOf(got.body), " "), "Missing permissions") {
		t.Errorf("the rbac message leaked to the caller: %v", got.body)
	}

	// An admin token does both.
	admin := "Bearer " + mint(t, testSecret, "HS256", "admin", time.Hour)
	for _, path := range []string{"/read", "/destroy"} {
		if got := call(t, m, path, admin); got.status != http.StatusOK || !got.ran {
			t.Errorf("admin on %s: status = %d, ran = %v, want 200 and the handler to run", path, got.status, got.ran)
		}
	}
}

// An arbitrary role string is not an admin, however close it looks.
func TestRequireAdminRejectsLookalikeRoles(t *testing.T) {
	m := NewMiddleware(nil, auth.NewVerifier(testSecret, true))
	for _, role := range []string{"", "user", "Admin", "ADMIN", "admin ", "eu_admin", "manager", "employee", "admin'--"} {
		got := call(t, m, "/destroy", "Bearer "+mint(t, testSecret, "HS256", role, time.Hour))
		if got.status != http.StatusForbidden {
			t.Errorf("role %q on a destructive route: status = %d, want 403", role, got.status)
		}
	}
}

// RequireAdmin's second gate is rbac. These are the scopes routes.go asks for;
// if rbac.ScopesFor stops granting one to RoleAdmin the route closes rather
// than silently losing its check, and this test says which.
func TestAdminHoldsTheScopesTheRoutesRequire(t *testing.T) {
	required := []rbac.Scope{
		rbac.ScopeOrgCreate,
		rbac.ScopeGroupCreate,
		rbac.ScopeAgentDeploy,
		rbac.ScopeAgentDisable,
		rbac.ScopeUserCreateManager,
		rbac.ScopeUserUpdateManager,
	}
	role := rbac.RoleAdmin
	if ok, missing, message := role.HasPermissions(required); !ok {
		t.Fatalf("RoleAdmin no longer holds %v: %s", missing, message)
	}
}

// A middleware built without a verifier must reject, not pass through. The
// stub it replaces failed exactly this way.
func TestNilVerifierFailsClosed(t *testing.T) {
	m := NewMiddleware(nil, nil)
	got := call(t, m, "/read", "Bearer "+mint(t, testSecret, "HS256", "admin", time.Hour))
	if got.status != http.StatusUnauthorized {
		t.Errorf("status = %d, want 401", got.status)
	}
	if got.ran {
		t.Error("the handler ran with no verifier configured")
	}
}

// AUTH_ENFORCED=false is the operator's lockout escape hatch: log what would
// have been rejected, allow it.
func TestAuthEnforcedFalseAllowsAndLogs(t *testing.T) {
	m := NewMiddleware(nil, auth.NewVerifier(testSecret, false))

	if got := call(t, m, "/read", ""); got.status != http.StatusOK || !got.ran {
		t.Errorf("no token with AUTH_ENFORCED=false: status = %d, ran = %v, want 200 and the handler to run", got.status, got.ran)
	}
	if got := call(t, m, "/destroy", "Bearer "+mint(t, testSecret, "HS256", "user", time.Hour)); got.status != http.StatusOK || !got.ran {
		t.Errorf("non-admin on a destructive route with AUTH_ENFORCED=false: status = %d, ran = %v, want 200 and the handler to run", got.status, got.ran)
	}
}

func valuesOf(m map[string]string) []string {
	out := make([]string, 0, len(m))
	for _, v := range m {
		out = append(out, v)
	}
	return out
}
