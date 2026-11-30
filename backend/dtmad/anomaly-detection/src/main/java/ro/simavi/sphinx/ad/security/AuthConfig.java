package ro.simavi.sphinx.ad.security;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.Ordered;
import ro.simavi.sphinx.auth.JwtAuthFilter;
import ro.simavi.sphinx.auth.JwtVerifier;
import ro.simavi.sphinx.auth.RoutePolicy;

/**
 * Wires AUTH-CONTRACT.md into AD. See JwtAuthFilter for why this is a servlet filter and not
 * Spring Security.
 */
@Configuration
public class AuthConfig {

    private static final Logger logger = LoggerFactory.getLogger(AuthConfig.class);

    /**
     * The contract is explicit: no default, no generated secret, no silently disabled auth. An
     * absent or blank JWT_SECRET stops the application here, before it ever binds port 5001.
     */
    @Bean
    public JwtVerifier jwtVerifier(@Value("${sphinx.auth.jwtSecret:}") String secret) {
        if (secret == null || secret.trim().isEmpty()) {
            throw new IllegalStateException(
                    "JWT_SECRET is not set. AD will not start without it - every route would be "
                            + "unauthenticated. Start via backend/start.sh, which exports it from "
                            + "the generated secrets file.");
        }
        return new JwtVerifier(secret);
    }

    @Bean
    public RoutePolicy adRoutePolicy() {
        return AdRoutePolicy.create();
    }

    @Bean
    public FilterRegistrationBean<JwtAuthFilter> jwtAuthFilter(JwtVerifier jwtVerifier,
                                                               RoutePolicy routePolicy,
                                                               @Value("${sphinx.auth.enforced:true}") boolean enforced) {
        if (!enforced) {
            logger.warn("************************************************************************");
            logger.warn("AUTH_ENFORCED=false - AD is accepting UNAUTHENTICATED requests on every");
            logger.warn("route. Rejections are logged instead. This is a diagnostic setting only;");
            logger.warn("it must never be used for a running deployment.");
            logger.warn("************************************************************************");
        }

        FilterRegistrationBean<JwtAuthFilter> registration =
                new FilterRegistrationBean<>(new JwtAuthFilter(jwtVerifier, routePolicy, enforced));
        registration.addUrlPatterns("/*");
        registration.setOrder(Ordered.HIGHEST_PRECEDENCE + 10);
        registration.setName("jwtAuthFilter");
        return registration;
    }
}
