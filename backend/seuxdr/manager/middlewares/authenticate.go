package middlewares

import (
	"SEUXDR/manager/auth"
	"SEUXDR/manager/rbac"
	"log"
	"net/http"

	"github.com/gin-gonic/gin"
	"gorm.io/gorm"
)

const invalidPayload = "Invalid Payload"

// The three response bodies the contract allows. They are deliberately
// identical for "no signature", "wrong signature", "wrong algorithm" and
// "expired": telling a caller which one it was is free reconnaissance.
const (
	msgNoCredentials = "authentication required"
	msgBadToken      = "invalid or expired token"
	msgForbidden     = "insufficient permissions"
)

// ClaimsContextKey is where Authenticate leaves the verified claims for the
// handlers and for RequireAdmin.
const ClaimsContextKey = "auth.claims"

type Middleware struct {
	db   *gorm.DB
	auth *auth.Verifier
}

// NewMiddleware builds the middleware set. A nil verifier is a programming
// error, not a configuration: Authenticate then rejects everything rather
// than passing it through, which is how the previous stub failed.
func NewMiddleware(db *gorm.DB, verifier *auth.Verifier) *Middleware {
	return &Middleware{db: db, auth: verifier}
}

// Authenticate requires a valid dashboard access token.
//
// It replaces the no-op stub that passed every request through. It does NOT
// apply to the agent-facing routes (/keepalive, /log, /download/raw,
// /register on the mTLS router): those carry an api_key/license_key
// credential of their own and are grouped separately in routes.go.
func (m *Middleware) Authenticate(c *gin.Context) {
	if m.auth == nil {
		log.Print("auth: middleware constructed without a verifier - rejecting every request")
		c.AbortWithStatusJSON(http.StatusUnauthorized, gin.H{"error": msgNoCredentials})
		return
	}

	header := c.GetHeader("Authorization")
	if header == "" {
		m.deny(c, http.StatusUnauthorized, msgNoCredentials, "no Authorization header")
		return
	}
	raw, ok := auth.BearerToken(header)
	if !ok {
		m.deny(c, http.StatusUnauthorized, msgBadToken, "malformed Authorization header")
		return
	}
	claims, err := m.auth.Parse(raw)
	if err != nil {
		// err can carry the token's own contents; log the reason, never the
		// token, and never send either to the caller.
		m.deny(c, http.StatusUnauthorized, msgBadToken, "token rejected: "+err.Error())
		return
	}

	c.Set(ClaimsContextKey, claims)
	c.Next()
}

// RequireAdmin gates the destructive and resource-spending routes. It runs
// after Authenticate, so the claims are already verified.
//
// Two gates, deliberately: the token's role must be exactly "admin" (the only
// privileged value the frontend mints), and that role must still hold the
// rbac scopes the route needs. The second is what finally gives
// rbac.HasPermissions a caller - it had none, so roles were stored and never
// enforced - and it means removing a scope from rbac.ScopesFor closes the
// route rather than silently doing nothing.
func (m *Middleware) RequireAdmin(required ...rbac.Scope) gin.HandlerFunc {
	return func(c *gin.Context) {
		claims := ClaimsFrom(c)
		if claims == nil {
			// Only reachable if the verifier let the request through in
			// AUTH_ENFORCED=false mode.
			m.deny(c, http.StatusForbidden, msgForbidden, "no verified claims on an admin-only route")
			return
		}

		if !claims.IsAdmin() {
			m.deny(c, http.StatusForbidden, msgForbidden, "role "+claims.Role+" is not admin")
			return
		}

		role, ok := rbac.GetRoleByName(claims.Role)
		if !ok {
			m.deny(c, http.StatusForbidden, msgForbidden, "role "+claims.Role+" is unknown to rbac")
			return
		}
		if allowed, _, message := role.HasPermissions(required); !allowed {
			// The message names the scopes; that is operator information, not
			// something a caller gets to read.
			m.deny(c, http.StatusForbidden, msgForbidden, message)
			return
		}

		c.Next()
	}
}

// ClaimsFrom returns the verified claims, or nil when there are none.
func ClaimsFrom(c *gin.Context) *auth.Claims {
	value, ok := c.Get(ClaimsContextKey)
	if !ok {
		return nil
	}
	claims, ok := value.(*auth.Claims)
	if !ok {
		return nil
	}
	return claims
}

// deny answers with the contract's body - or, under AUTH_ENFORCED=false, logs
// what it would have answered and lets the request through so an operator can
// diagnose a lockout.
func (m *Middleware) deny(c *gin.Context, status int, message, reason string) {
	if m.auth != nil && !m.auth.Enforced() {
		log.Printf("AUTH_ENFORCED=false: would have answered %d to %s %s (%s) - allowing",
			status, c.Request.Method, c.Request.URL.Path, reason)
		c.Next()
		return
	}
	log.Printf("auth: %d %s %s (%s)", status, c.Request.Method, c.Request.URL.Path, reason)
	c.AbortWithStatusJSON(status, gin.H{"error": message})
}
