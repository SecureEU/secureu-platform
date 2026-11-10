# Platform authentication contract

**Status: authoritative. Every backend implements exactly this.**

Written before implementation so the Go, Python and Java services end up with one
scheme rather than three. If something here is wrong, change this file and say
so — do not deviate silently in one service.

---

## The situation this fixes

~160 routes across nine services accept unauthenticated requests. Among them:
`POST /api/agent/deactivate` (remote fleet shutdown by integer enumeration),
`DELETE /vsp/predictions` (unfiltered delete-all), `POST /metasploit/start`
(real exploitation of any resolvable IPv4, running as root), and
`POST /sphinx/ad/update/reputation` (deletes the C&C blacklist and refetches from
an attacker-supplied URL).

Verified on the clone-1 install, 2026-11-10:

```
GET    http://localhost:3000/proxy/pentest/scans              -> 200
GET    http://localhost:3001/scans                            -> 200
DELETE http://localhost:3000/proxy/pentest/scans/<id>         -> 404 (reached the handler)
DELETE http://localhost:3001/scans/<id>                       -> 404 (reached the handler)
GET    http://localhost:3001/overview  (no credentials)       -> 200
```

Both paths reach the service: the same-origin `/proxy/*` rewrite (which forwards
**every** method) and the baked direct URL `http://172.16.204.234:3001` that the
browser bundle actually uses. **Enforcement therefore belongs in each service,
not in the proxy.** Securing only the proxy leaves every service port open.

## The thing that makes this cheap

`frontend/lib/auth.js:137` **already sends `Authorization: Bearer <token>` on
every request**, and every backend ignores it. `JWT_SECRET` is already generated
per deployment by `gen-secrets.sh` and already exported into the backend
processes by `start.sh`.

So this is not a new auth system. It is validating a token that is already on
the wire, with a secret the services already hold.

---

## The contract

### Token

* **Transport:** `Authorization: Bearer <jwt>`.
* **Algorithm:** HS256. **Reject any token whose header `alg` is not exactly
  `HS256`** — in particular `none`, and any RS*/ES* value, which is the
  algorithm-confusion attack. Do not let the library pick the algorithm from the
  token.
* **Secret:** the `JWT_SECRET` environment variable. A service that starts
  without it must **fail to start**, loudly. It must never fall back to a
  default, generate one, or disable auth.
* **Claims**, as minted by `frontend/app/api/v1/auth/login/route.js:39`:

  | claim | meaning |
  |---|---|
  | `sub` | user id (Mongo ObjectId as a string) |
  | `email` | user email |
  | `role` | `"admin"` or anything else (treat non-`admin` as a normal user) |
  | `exp` | expiry; access tokens live 15 minutes |

* **Validate:** signature, `alg`, and `exp`. Reject expired tokens. There is no
  `iss`/`aud` today; do not invent one unilaterally.

### Responses

| case | status | body |
|---|---|---|
| no `Authorization` header | `401` | `{"error": "authentication required"}` |
| malformed header, bad signature, wrong alg, expired | `401` | `{"error": "invalid or expired token"}` |
| valid token, insufficient role | `403` | `{"error": "insufficient permissions"}` |

Never echo the token, the secret, or the parse error back to the caller. Log the
reason server-side.

### What requires what

* **Every route requires a valid token**, except the exemptions below.
* **Destructive or resource-spending routes additionally require `role == "admin"`.**
  That is: anything that deletes, overwrites, starts a scan or exploitation run,
  deactivates an agent, truncates a table, or triggers an outbound fetch to a
  caller-supplied URL.
* **Exempt — no token:**
  * health/readiness endpoints (`/health`, `/actuator/health`, `/api/status`),
    because the orchestration layer polls them. They must not leak anything
    beyond liveness.
  * the agent-facing SEUXDR endpoints that authenticate by their own
    api_key/license_key mechanism (`CheckCredentials` in
    `manager/api/agentauthenticationservice/authentication_service.go:76`).
    Those have a real credential already — do not bolt a user JWT onto an agent
    protocol. Leave that path alone and say so in your report.

### CORS

Services currently send `AllowOrigins: ["*"]`. With credentials in a header this
is exploitable from any page the user visits. Restrict to the dashboard origin,
read from an env var (`DASHBOARD_ORIGIN`), defaulting to the deployment's own
`SERVER_IP`-derived origin. Do not pair `*` with `allow_credentials`.

### Rollout safety

Add `AUTH_ENFORCED` (default **`true`**). Setting it to `false` logs every
request that *would* have been rejected, and allows it. This exists so an
operator can diagnose a lockout on a running deployment — **not** so it can ship
disabled. `install.sh`/`start.sh` must never set it to `false`, and a service
started with `AUTH_ENFORCED=false` must log a prominent warning on every startup.

### What NOT to do

* Do not add a second token type, a shared API key, or per-service secrets.
* Do not put the token in a query parameter (it lands in access logs).
* Do not change the frontend's login flow, token lifetime, or refresh rotation —
  they are already correct (bcrypt cost 12, rotating refresh tokens, per-deployment
  secret).
* Do not touch the SEUXDR agent registration/keep-alive protocol.
* Do not weaken anything to make a test pass. If a route cannot be secured
  without breaking a caller, report it instead of exempting it quietly.

---

## Per-service notes

| service | port | framework | entry point |
|---|---|---|---|
| pentest | 3001 | Go / Echo | `backend/pentest/server/server.go:30-46` |
| seuxdr manager | 8443, 8081 | Go / Gin | `backend/seuxdr/manager/routes/routes.go`, and the **no-op stub** at `middlewares/authenticate.go:18-22` |
| sslchecker | 5000 | Python / Flask | `backend/sslchecker/app/routes.py` |
| vsp | 5002 | Python / Flask | `backend/vsp/Vulnerability_Score_Prediction.py` |
| sqs | 8000 | Python / FastAPI | `backend/sqs/app/` |
| darkweb | 8001 | Python / FastAPI | `backend/darkweb/main.py` |
| redflags | 8002 | Python / FastAPI | `backend/redflags/api/main.py` (its API key is commented out at `:63-66`) |
| DTM | 8087 | Java / Spring | `backend/dtmad/data-traffic-monitoring` |
| AD | 5001 | Java / Spring | `backend/dtmad/anomaly-detection` |

`middlewares/authenticate.go:18-22` currently reads, verbatim:

```go
// Authenticate is a no-op middleware - authentication has been disabled
func (m *Middleware) Authenticate(c *gin.Context) {
	// No authentication required - pass through all requests
	c.Next()
}
```

`rbac.HasPermissions` (`rbac/rbac.go:110`) has **zero callers** — roles are
stored and never enforced. Wire the stub up rather than inventing a parallel
mechanism.

---

## Definition of done

1. Every non-exempt route returns 401 without a token and works with one.
2. Every destructive route returns 403 for a non-admin token.
3. A service with no `JWT_SECRET` refuses to start.
4. A token signed with the wrong secret, with `alg: none`, or expired, is rejected.
5. Tests covering 1–4 live with the service and run from `./run-tests.sh`.
6. The dashboard still works end to end against the clone-1 install — log in,
   load every page, run a scan. A fix that secures the API and breaks the product
   is not done.
