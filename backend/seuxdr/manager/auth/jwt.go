// Package auth validates the dashboard's access tokens.
//
// The scheme is the one in AUTH-CONTRACT.md, shared by every backend: an
// HS256 JWT in `Authorization: Bearer <jwt>`, signed with the per-deployment
// JWT_SECRET that frontend/lib/jwt.js uses to mint it.
//
// This is deliberately separate from config.AuthConfig, which signs RS256
// tokens with the manager's own key pair for authenticationservice. That is a
// different, inward-facing mechanism and is left alone; the dashboard has
// never used it.
//
// It is also separate from the agent credential path
// (api/agentauthenticationservice.CheckCredentials): agents authenticate with
// api_key/license_key/group/uuid, and nothing here touches that.
package auth

import (
	"errors"
	"fmt"
	"log"
	"os"
	"strings"

	"github.com/golang-jwt/jwt/v5"
)

// RoleAdmin is the only privileged value of the `role` claim. The frontend
// mints "admin" for the first setup user and "user" for everyone else.
const RoleAdmin = "admin"

// Claims is the token frontend/app/api/v1/auth/login/route.js:39 mints. There
// is no org claim today, so nothing here can scope a request to a tenant.
type Claims struct {
	Email string `json:"email"`
	Role  string `json:"role"`
	jwt.RegisteredClaims
}

// IsAdmin reports whether the token carries exactly the admin role.
func (c *Claims) IsAdmin() bool { return c.Role == RoleAdmin }

// Verifier holds the deployment secret and the enforcement switch.
type Verifier struct {
	secret   []byte
	enforced bool
}

// Load reads the environment. It returns an error - rather than falling back
// to a generated or default secret - when JWT_SECRET is absent, so that main()
// can refuse to start.
func Load() (*Verifier, error) {
	secret := os.Getenv("JWT_SECRET")
	if secret == "" {
		return nil, errors.New("JWT_SECRET is not set - refusing to start, because starting would serve every route unauthenticated")
	}

	enforced := true
	// Only the literal "false" disables enforcement. A typo must fail safe.
	if v, ok := os.LookupEnv("AUTH_ENFORCED"); ok && strings.EqualFold(strings.TrimSpace(v), "false") {
		enforced = false
		log.Print("************************************************************")
		log.Print("WARNING: AUTH_ENFORCED=false - requests that WOULD be rejected are being allowed.")
		log.Print("WARNING: This is a diagnostic mode for an operator debugging a lockout.")
		log.Print("WARNING: It must never be used in a deployment serving real traffic.")
		log.Print("************************************************************")
	}

	return &Verifier{secret: []byte(secret), enforced: enforced}, nil
}

// NewVerifier builds a Verifier directly. For tests.
func NewVerifier(secret string, enforced bool) *Verifier {
	return &Verifier{secret: []byte(secret), enforced: enforced}
}

// Enforced reports whether a failed check rejects the request or only logs it.
func (v *Verifier) Enforced() bool { return v.enforced }

// Parse validates signature, algorithm and expiry.
//
// WithValidMethods rejects the token before the key function runs, which is
// what closes the algorithm-confusion hole: `alg: none` and any RS*/ES* value
// never reach a key lookup. The explicit check inside the key function is a
// second, independent gate - a library default must not be the only thing
// standing between a caller and an unsigned token. (The RSA check in
// config/auth_config.go:133 is the type-assert form, which for HMAC would
// admit HS384 and HS512; this compares the algorithm name exactly.)
func (v *Verifier) Parse(raw string) (*Claims, error) {
	claims := &Claims{}
	_, err := jwt.ParseWithClaims(raw, claims, func(t *jwt.Token) (interface{}, error) {
		if t.Method.Alg() != jwt.SigningMethodHS256.Alg() {
			return nil, fmt.Errorf("unexpected signing algorithm %q", t.Method.Alg())
		}
		return v.secret, nil
	},
		jwt.WithValidMethods([]string{jwt.SigningMethodHS256.Alg()}),
		// jwt/v5 accepts a token with no exp at all unless this is set, which
		// would make a leaked token valid for ever.
		jwt.WithExpirationRequired(),
	)
	if err != nil {
		return nil, err
	}
	return claims, nil
}

// BearerToken pulls the credential out of the header, rejecting anything that
// is not exactly one "Bearer <token>".
func BearerToken(header string) (string, bool) {
	const prefix = "Bearer "
	if len(header) <= len(prefix) || !strings.EqualFold(header[:len(prefix)], prefix) {
		return "", false
	}
	token := strings.TrimSpace(header[len(prefix):])
	if token == "" || strings.ContainsAny(token, " \t") {
		return "", false
	}
	return token, true
}

// DashboardOrigins is the CORS allow-list.
//
// Both routers answered AllowOriginFunc: return true with
// AllowCredentials: true, and the dashboard sends the user's bearer token on
// every request: any page the user visited could call this API as them.
// DASHBOARD_ORIGIN (comma-separated) wins; otherwise the deployment's own
// SERVER_IP-derived dashboard origin; otherwise local development.
func DashboardOrigins() []string {
	if raw := strings.TrimSpace(os.Getenv("DASHBOARD_ORIGIN")); raw != "" {
		var out []string
		for _, o := range strings.Split(raw, ",") {
			if o = strings.TrimSpace(o); o != "" {
				out = append(out, o)
			}
		}
		if len(out) > 0 {
			return out
		}
	}
	if ip := strings.TrimSpace(os.Getenv("SERVER_IP")); ip != "" {
		return []string{"http://" + ip + ":3000", "https://" + ip}
	}
	return []string{"http://localhost:3000"}
}
