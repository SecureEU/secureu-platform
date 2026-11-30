package routes

import (
	"SEUXDR/manager/auth"
	conf "SEUXDR/manager/config"
	"SEUXDR/manager/handlers"
	"SEUXDR/manager/middlewares"
	"SEUXDR/manager/rbac"
	"net/http"

	"github.com/gin-contrib/cors"
	"github.com/gin-gonic/gin"
)

const contentLengthHeader = "Content-Length"

// corsConfig is the shared browser policy.
//
// Both routers used to answer AllowOriginFunc: func(string) bool { return true }
// together with AllowCredentials: true. The dashboard sends the user's bearer
// token on every request, so any page the user visited could call this API as
// them. The allow-list now comes from DASHBOARD_ORIGIN or the deployment's
// SERVER_IP, and AllowCredentials is off: the credential is a header the
// dashboard sets explicitly, not a cookie the browser attaches.
func corsConfig(allowWebSockets bool) cors.Config {
	return cors.Config{
		AllowOrigins:     auth.DashboardOrigins(),
		AllowMethods:     []string{"GET", "POST", "PUT", "DELETE", "OPTIONS"},
		AllowHeaders:     []string{"Origin", contentLengthHeader, "Content-Type", "Authorization"},
		ExposeHeaders:    []string{contentLengthHeader, "Content-Disposition", "X-Agent-Version"},
		AllowCredentials: false,
		AllowWebSockets:  allowWebSockets,
	}
}

func InitializemTLSRoutes(h *handlers.Handlers, m *middlewares.Middleware) *gin.Engine {
	router := gin.New()
	router.Use(gin.Recovery())
	router.Use(cors.New(corsConfig(false)))

	// server.SetCors(router)
	mainRouter := router.Group("/api")
	mainRouter.Use(m.CustomLogger("logs/registrations.log", "registration"))
	mainRouter.Use(m.LimitBody)
	mainRouter.Use(m.Limiter)

	// Agent enrolment. This is the api_key/license_key path
	// (api/agentauthenticationservice.CheckCredentials) and it stays exactly as
	// it was: an agent has no user token and never will.
	mainRouter.POST("/register", h.Register)
	mainRouter.GET("/status", func(c *gin.Context) {
		c.JSON(200, gin.H{
			"message": "Ok",
		})
	})

	return router

}

func InitializeTLSRoutes(h *handlers.Handlers, m *middlewares.Middleware, cfg conf.Configuration) *gin.Engine {
	router := gin.New()
	router.Use(gin.Recovery())
	router.Use(cors.New(corsConfig(true)))

	mainRouter := router.Group("/api")
	mainRouter.Use(m.CustomLogger("logs/server.log", "SEUXDR"))
	// Every handler binds the whole body before validating a field, so the
	// ceiling has to be enforced before the handler runs.
	mainRouter.Use(m.LimitBody)
	// Limiter only throttles the paths in needLimiterRoutes, which is
	// /api/register - on this router that is UserRegister, an unauthenticated
	// account-creation endpoint. The dashboard's routes are untouched.
	mainRouter.Use(m.Limiter)

	// ─── No token ────────────────────────────────────────────────────────────
	//
	// mainRouter itself carries no authentication, so only the routes
	// registered directly on it are exempt. Everything else hangs off the
	// groups below. The exemptions are the agent protocol and liveness:
	//
	//   /keepalive        the agent's heartbeat and update check
	//   /download/raw/:id the agent downloading its own update, by the URL
	//                     agentversionservice:177 hands it in that heartbeat
	//   /log              the agent's log websocket, which authenticates every
	//                     frame with CheckCredentials inside
	//                     websocketservice.processLegacyLogMessage
	//   /certs/server-ca.crt  the trust anchor an agent fetches before it can
	//                     speak TLS to any of the above; a CA certificate is
	//                     public by construction
	//   /status           liveness, polled by start.sh and deploy.yml
	//
	// Bolting a user JWT onto any of these would break every deployed agent.
	mainRouter.POST("/keepalive", h.KeepAliveWithUpdateCheck)
	mainRouter.GET("/download/raw/:agentUUID", h.DownloadExecutableByURL)
	mainRouter.GET("/log", h.Log)
	mainRouter.GET("/status", func(c *gin.Context) {
		c.JSON(200, gin.H{
			"message": "Ok",
		})
	})
	if !cfg.USE_SYSTEM_CA {
		mainRouter.GET("/certs/server-ca.crt", h.GetTLSCerts)
	}
	// A CORS preflight carries no credentials by definition. This handler used
	// to answer it with a hardcoded Access-Control-Allow-Origin: *.
	mainRouter.OPTIONS("/view-alerts", func(c *gin.Context) {
		c.Status(http.StatusOK)
	})

	// ─── Valid token, any role ───────────────────────────────────────────────
	authed := mainRouter.Group("")
	authed.Use(m.Authenticate)

	authed.POST("/orgs", h.ManageOrgs)
	authed.POST("/view/agents", h.ViewAgents)
	authed.POST("/view/alerts", h.ViewAlerts)
	authed.POST("/view/alerts/stats", h.ViewAlertStats)
	authed.POST("/users", h.ManageUsers)
	authed.GET("/download/agent", h.DownloadAgentWithVersion)
	authed.POST("/change-password", h.ChangePassword)
	authed.POST("/login", h.Login)
	authed.POST("/logout", h.LogOut)

	// ─── Valid token, role == admin, holding the rbac scope ──────────────────
	//
	// Each scope here is one rbac.ScopesFor grants to RoleAdmin, so the check
	// is a real gate and not a tautology that would 403 the only role the
	// frontend mints. ScopeUserCreateAdmin and ScopeUserUpdateAdmin are
	// granted to nobody, so requiring them would lock out every caller.
	admin := authed.Group("")

	admin.POST("/create/org", m.RequireAdmin(rbac.ScopeOrgCreate), h.CreateOrg)
	admin.POST("/create/group", m.RequireAdmin(rbac.ScopeGroupCreate), h.CreateGroup)
	admin.POST("/create/agent", m.RequireAdmin(rbac.ScopeAgentDeploy), h.GenerateAgentClientWithVersion)
	admin.POST("/agent/activate", m.RequireAdmin(rbac.ScopeAgentDisable), h.ActivateAgent)
	// Remote fleet shutdown: the agent reads "deactivated" on its next
	// keep-alive and terminates itself.
	admin.POST("/agent/deactivate", m.RequireAdmin(rbac.ScopeAgentDisable), h.DeactivateAgent)
	admin.POST("/create/user", m.RequireAdmin(rbac.ScopeUserCreateManager), h.CreateUser)
	// UserRegister creates an account with rbac.RoleAdmin.Name hardcoded
	// (handlers/user_actions.go:348), so it is account creation at the highest
	// role this product has.
	admin.POST("/register", m.RequireAdmin(rbac.ScopeUserCreateManager), h.UserRegister)
	admin.PUT("/update/user/:user_id", m.RequireAdmin(rbac.ScopeUserUpdateManager), h.UpdateUser)

	return router

}
