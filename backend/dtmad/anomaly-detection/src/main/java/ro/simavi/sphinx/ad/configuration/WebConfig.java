package ro.simavi.sphinx.ad.configuration;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.servlet.config.annotation.CorsRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

@Configuration
//@EnableWebMvc
public class WebConfig implements WebMvcConfigurer {

    /**
     * AUTH-CONTRACT.md asks for the browser origin to come from DASHBOARD_ORIGIN. When it is set
     * (comma-separated) it replaces the list below outright; when it is not, the historical
     * development list is kept so an existing install is not locked out by an upgrade.
     * allowCredentials stays false: the dashboard authenticates with an Authorization header.
     */
    @Value("${sphinx.auth.dashboardOrigin:}")
    private String dashboardOrigin;

    private static final String[] DEFAULT_ORIGINS = {
            "http://localhost:3000",
            "http://localhost:3001",
            "http://localhost:7343",
            "http://localhost:3002",
            "http://localhost:3003",
            "http://localhost:1337",
            "http://localhost:1338",
            "http://localhost:80",
            "http://172.18.0.6:3001",
            "http://polaris.146.124.106.181.nip.io"
    };

    @Override
    public void addCorsMappings(CorsRegistry registry) {
        registry.addMapping("/**")
                .allowedOrigins(resolveOrigins())
                .allowCredentials(false).maxAge(3600);
    }

    private String[] resolveOrigins() {
        if (dashboardOrigin == null || dashboardOrigin.trim().isEmpty()) {
            return DEFAULT_ORIGINS;
        }
        String[] configured = dashboardOrigin.split(",");
        for (int i = 0; i < configured.length; i++) {
            configured[i] = configured[i].trim();
        }
        return configured;
    }

//    @Bean
//    public InternalResourceViewResolver defaultViewResolver() {
//        return new InternalResourceViewResolver();
//    }

}