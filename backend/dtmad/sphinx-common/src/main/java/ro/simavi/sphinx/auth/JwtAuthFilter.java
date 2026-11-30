package ro.simavi.sphinx.auth;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.web.cors.CorsUtils;
import org.springframework.web.filter.OncePerRequestFilter;
import org.springframework.web.util.UrlPathHelper;

import javax.servlet.FilterChain;
import javax.servlet.ServletException;
import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.HttpServletResponse;
import java.io.IOException;

/**
 * Enforces AUTH-CONTRACT.md on every request the DTM and AD servlets serve.
 *
 * A plain servlet filter rather than Spring Security: neither application has
 * spring-boot-starter-security on the classpath, and adding it to a Spring Boot 2.3 app brings a
 * default filter chain (form login, HTTP basic, CSRF, its own 401/403 bodies) that would have to
 * be disabled piece by piece before any of the contract's behaviour could be written. This filter
 * is the whole mechanism, in one readable place, with the contract's exact statuses and bodies.
 *
 * Request attribute {@link #PRINCIPAL_ATTRIBUTE} carries the verified caller to the handlers for
 * anything that later wants to audit who did what.
 */
public class JwtAuthFilter extends OncePerRequestFilter {

    public static final String PRINCIPAL_ATTRIBUTE = "sphinx.auth.principal";

    private static final String BEARER_PREFIX = "Bearer ";

    private static final String BODY_NO_CREDENTIALS = "{\"error\": \"authentication required\"}";
    private static final String BODY_BAD_TOKEN = "{\"error\": \"invalid or expired token\"}";
    private static final String BODY_FORBIDDEN = "{\"error\": \"insufficient permissions\"}";

    private static final Logger logger = LoggerFactory.getLogger(JwtAuthFilter.class);

    private final JwtVerifier verifier;
    private final RoutePolicy policy;
    private final boolean enforced;
    private final UrlPathHelper pathHelper = new UrlPathHelper();

    public JwtAuthFilter(JwtVerifier verifier, RoutePolicy policy, boolean enforced) {
        this.verifier = verifier;
        this.policy = policy;
        this.enforced = enforced;
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {

        // CORS preflight carries no Authorization header by design, and the CORS handling in both
        // apps lives in Spring MVC - behind this filter - so rejecting it would break every
        // cross-origin write before the real request is ever sent.
        if (CorsUtils.isPreFlightRequest(request)) {
            chain.doFilter(request, response);
            return;
        }

        Denial denial = evaluate(request);

        if (denial == null) {
            chain.doFilter(request, response);
            return;
        }

        if (!enforced) {
            logger.warn("AUTH_ENFORCED=false: allowing {} {} which would have been rejected with {} ({})",
                    request.getMethod(), describe(request), denial.status, denial.reason);
            chain.doFilter(request, response);
            return;
        }

        logger.warn("Rejected {} {} with {}: {}", request.getMethod(), describe(request), denial.status, denial.reason);
        write(response, denial);
    }

    /** @return null when the request may proceed, otherwise what to answer and why. */
    private Denial evaluate(HttpServletRequest request) {
        String path = pathHelper.getLookupPathForRequest(request);
        RoutePolicy.Access required = policy.classify(request.getMethod(), path);

        if (required == RoutePolicy.Access.PUBLIC) {
            return null;
        }

        String header = request.getHeader("Authorization");
        if (header == null || header.trim().isEmpty()) {
            return new Denial(HttpServletResponse.SC_UNAUTHORIZED, BODY_NO_CREDENTIALS, "no Authorization header");
        }
        if (!header.startsWith(BEARER_PREFIX)) {
            return new Denial(HttpServletResponse.SC_UNAUTHORIZED, BODY_BAD_TOKEN, "Authorization header is not a Bearer token");
        }

        AuthPrincipal principal;
        try {
            principal = verifier.verify(header.substring(BEARER_PREFIX.length()).trim());
        } catch (InvalidTokenException e) {
            // logged here, never echoed to the caller
            return new Denial(HttpServletResponse.SC_UNAUTHORIZED, BODY_BAD_TOKEN, e.getMessage());
        }

        if (required == RoutePolicy.Access.ADMIN && !principal.isAdmin()) {
            return new Denial(HttpServletResponse.SC_FORBIDDEN, BODY_FORBIDDEN,
                    "role '" + principal.getRole() + "' is not admin (sub=" + principal.getSubject() + ")");
        }

        request.setAttribute(PRINCIPAL_ATTRIBUTE, principal);
        return null;
    }

    /**
     * Writes the body directly. response.sendError() would hand the request to Boot's /error
     * handler, which replaces the contract's body with its own JSON.
     */
    private void write(HttpServletResponse response, Denial denial) throws IOException {
        response.resetBuffer();
        response.setStatus(denial.status);
        response.setContentType("application/json;charset=UTF-8");
        response.setHeader("Cache-Control", "no-store");
        response.getWriter().write(denial.body);
        response.getWriter().flush();
    }

    /** The path as routed, so a log line cannot be forged with a crafted query string. */
    private String describe(HttpServletRequest request) {
        return RoutePolicy.normalize(pathHelper.getLookupPathForRequest(request));
    }

    private static final class Denial {
        private final int status;
        private final String body;
        private final String reason;

        private Denial(int status, String body, String reason) {
            this.status = status;
            this.body = body;
            this.reason = reason;
        }
    }
}
