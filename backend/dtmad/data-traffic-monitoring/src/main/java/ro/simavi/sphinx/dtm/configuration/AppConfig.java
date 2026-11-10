package ro.simavi.sphinx.dtm.configuration;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.ApplicationContext;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.servlet.config.annotation.CorsRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

@Configuration
public class AppConfig {

    @Autowired
    private ApplicationContext context;

    /*
    @Bean
    public MessagingSystemService messagingSystemService(@Value("${service.messagingSystemService}") String qualifier) {
        return (MessagingSystemService) context.getBean(qualifier);
    }
    */

    /**
     * AUTH-CONTRACT.md asks for the browser origin to come from DASHBOARD_ORIGIN. When it is set
     * (comma-separated, one entry per origin) it replaces the list below outright; when it is
     * not, the historical development list is kept so an existing install is not locked out by
     * an upgrade. allowCredentials stays false: the dashboard authenticates with an Authorization
     * header, not a cookie, and "*" is never paired with credentials.
     */
    @Value("${sphinx.auth.dashboardOrigin:}")
    private String dashboardOrigin;

    private static final String[] DEFAULT_ORIGINS = {
            "http://localhost:3000",
            "http://localhost:3001",
            "http://localhost:8087",
            "http://localhost:3002",
            "http://localhost:1337",
            "http://localhost:80",
            "http://172.18.0.6:3001",
            "http://polaris.146.124.106.181.nip.io"
    };

    @Bean
    public WebMvcConfigurer corsConfigurer() {
        final String[] origins = resolveOrigins();
        return new WebMvcConfigurer() {
            @Override
            public void addCorsMappings(CorsRegistry registry) {
                registry.addMapping("/**")
                        .allowedOrigins(origins)
                        .allowCredentials(false).maxAge(3600);
            }
        };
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
}
