package auth

// These are the same vectors as backend/pentest/auth/auth_test.go on purpose:
// AUTH-CONTRACT.md says every backend implements exactly one scheme, so the
// two Go services must accept and reject exactly the same tokens.

import (
	"os"
	"strings"
	"testing"
	"time"

	"github.com/golang-jwt/jwt/v5"
)

const testSecret = "d0dd1f8f2a0e4b6c9d1e3f5a7b9c1d3e5f7a9b1c3d5e7f9a1b3c5d7e9f1a3b5c"

// Mint signs a token the way frontend/lib/jwt.js does.
func mint(t *testing.T, secret, alg, role string, exp time.Duration) string {
	t.Helper()
	method := jwt.GetSigningMethod(alg)
	if method == nil {
		t.Fatalf("unknown signing method %q", alg)
	}
	claims := &Claims{
		Email: "someone@example.com",
		Role:  role,
		RegisteredClaims: jwt.RegisteredClaims{
			Subject:   "507f1f77bcf86cd799439011",
			ExpiresAt: jwt.NewNumericDate(time.Now().Add(exp)),
		},
	}
	signed, err := jwt.NewWithClaims(method, claims).SignedString([]byte(secret))
	if err != nil {
		t.Fatalf("sign %s: %v", alg, err)
	}
	return signed
}

// noneToken is an unsigned token with `alg: none` - the algorithm-confusion
// attack. jwt/v5 refuses to sign one, so it is assembled by hand.
func noneToken(t *testing.T) string {
	t.Helper()
	claims := jwt.MapClaims{"sub": "1", "role": "admin", "exp": time.Now().Add(time.Hour).Unix()}
	signed, err := jwt.NewWithClaims(jwt.SigningMethodNone, claims).SignedString(jwt.UnsafeAllowNoneSignatureType)
	if err != nil {
		t.Fatalf("build alg:none token: %v", err)
	}
	return signed
}

func TestLoadRequiresSecret(t *testing.T) {
	t.Setenv("JWT_SECRET", "")
	t.Setenv("AUTH_ENFORCED", "")
	if _, err := Load(); err == nil {
		t.Fatal("Load succeeded without JWT_SECRET: the service would start unauthenticated")
	}

	t.Setenv("JWT_SECRET", testSecret)
	v, err := Load()
	if err != nil {
		t.Fatalf("Load with a secret: %v", err)
	}
	if !v.enforced {
		t.Error("enforcement must default to on")
	}
}

func TestLoadAuthEnforced(t *testing.T) {
	cases := []struct {
		name     string
		value    string
		set      bool
		enforced bool
	}{
		{"unset defaults to enforced", "", false, true},
		{"empty defaults to enforced", "", true, true},
		{"true", "true", true, true},
		{"typo fails safe", "fasle", true, true},
		{"0 is not false", "0", true, true},
		{"false disables", "false", true, false},
		{"FALSE disables", "FALSE", true, false},
		{"padded false disables", " false ", true, false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Setenv("JWT_SECRET", testSecret)
			if tc.set {
				t.Setenv("AUTH_ENFORCED", tc.value)
			} else {
				os.Unsetenv("AUTH_ENFORCED")
			}
			v, err := Load()
			if err != nil {
				t.Fatalf("Load: %v", err)
			}
			if v.enforced != tc.enforced {
				t.Errorf("enforced = %v, want %v", v.enforced, tc.enforced)
			}
		})
	}
}

func TestParse(t *testing.T) {
	v := NewVerifier(testSecret, true)

	cases := []struct {
		name  string
		token string
		ok    bool
	}{
		{"valid admin", mint(t, testSecret, "HS256", "admin", time.Hour), true},
		{"valid user", mint(t, testSecret, "HS256", "user", time.Hour), true},
		{"wrong secret", mint(t, "not-the-deployment-secret", "HS256", "admin", time.Hour), false},
		{"expired", mint(t, testSecret, "HS256", "admin", -time.Minute), false},
		{"alg none", noneToken(t), false},
		{"alg HS384", mint(t, testSecret, "HS384", "admin", time.Hour), false},
		{"alg HS512", mint(t, testSecret, "HS512", "admin", time.Hour), false},
		{"garbage", "not.a.token", false},
		{"empty", "", false},
		{"header only", strings.SplitN(mint(t, testSecret, "HS256", "admin", time.Hour), ".", 2)[0], false},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			claims, err := v.Parse(tc.token)
			if tc.ok && err != nil {
				t.Fatalf("Parse: %v", err)
			}
			if !tc.ok && err == nil {
				t.Fatalf("Parse accepted %s (role %q)", tc.name, claims.Role)
			}
		})
	}
}

// A token with no exp claim must be rejected: without WithExpirationRequired
// jwt/v5 accepts it, and a leaked token would then be valid for ever.
func TestParseRejectsTokenWithoutExpiry(t *testing.T) {
	v := NewVerifier(testSecret, true)
	signed, err := jwt.NewWithClaims(jwt.SigningMethodHS256, jwt.MapClaims{
		"sub": "1", "role": "admin",
	}).SignedString([]byte(testSecret))
	if err != nil {
		t.Fatalf("sign: %v", err)
	}
	if _, err := v.Parse(signed); err == nil {
		t.Error("a token with no exp was accepted")
	}
}

// The secret is the JWT_SECRET string verbatim. gen-secrets.sh writes hex and
// jsonwebtoken signs with those characters, not with the decoded bytes.
func TestSecretIsUsedVerbatim(t *testing.T) {
	v := NewVerifier(testSecret, true)
	if _, err := v.Parse(mint(t, testSecret, "HS256", "admin", time.Hour)); err != nil {
		t.Fatalf("a token signed with the literal secret must verify: %v", err)
	}
}

func TestBearerToken(t *testing.T) {
	cases := []struct {
		header string
		want   string
		ok     bool
	}{
		{"Bearer abc.def.ghi", "abc.def.ghi", true},
		{"bearer abc.def.ghi", "abc.def.ghi", true},
		{"Bearer  abc.def.ghi", "abc.def.ghi", true},
		{"", "", false},
		{"abc.def.ghi", "", false},
		{"Bearer", "", false},
		{"Bearer ", "", false},
		{"Basic dXNlcjpwYXNz", "", false},
		{"Token abc.def.ghi", "", false},
		{"Bearer abc def", "", false},
	}
	for _, tc := range cases {
		got, ok := BearerToken(tc.header)
		if ok != tc.ok || got != tc.want {
			t.Errorf("BearerToken(%q) = %q,%v want %q,%v", tc.header, got, ok, tc.want, tc.ok)
		}
	}
}

func TestDashboardOrigins(t *testing.T) {
	cases := []struct {
		name             string
		origin, serverIP string
		want             []string
	}{
		{"explicit", "https://dash.example.com", "10.0.0.1", []string{"https://dash.example.com"}},
		{"list", "https://a.example.com, https://b.example.com", "", []string{"https://a.example.com", "https://b.example.com"}},
		{"from server ip", "", "192.168.3.220", []string{"http://192.168.3.220:3000", "https://192.168.3.220"}},
		{"local development", "", "", []string{"http://localhost:3000"}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Setenv("DASHBOARD_ORIGIN", tc.origin)
			t.Setenv("SERVER_IP", tc.serverIP)
			got := DashboardOrigins()
			if strings.Join(got, "|") != strings.Join(tc.want, "|") {
				t.Errorf("DashboardOrigins() = %v, want %v", got, tc.want)
			}
			for _, o := range got {
				if o == "*" {
					t.Error("the wildcard origin must never be produced")
				}
			}
		})
	}
}
