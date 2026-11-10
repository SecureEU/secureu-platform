package ro.simavi.sphinx.dtm.security;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockFilterChain;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import ro.simavi.sphinx.auth.JwtAuthFilter;
import ro.simavi.sphinx.auth.JwtVerifier;
import ro.simavi.sphinx.auth.RoutePolicy;
import ro.simavi.sphinx.dtm.TestJwt;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;

/**
 * AUTH-CONTRACT.md end to end for DTM, through the real filter and the real route policy, with
 * no Spring context - the same style as the rest of this module's suite, which is why it runs.
 *
 * The routes exercised here are the ones named in the finding: the SSRF save, the GET-deletes
 * across the catalogues, the capture stop/start blackout and the realtime packet tap.
 */
class DtmAuthFilterTest {

    private static final String NO_CREDENTIALS = "{\"error\": \"authentication required\"}";
    private static final String BAD_TOKEN = "{\"error\": \"invalid or expired token\"}";
    private static final String FORBIDDEN = "{\"error\": \"insufficient permissions\"}";

    private final RoutePolicy policy = DtmRoutePolicy.create();

    private MockHttpServletResponse call(String method, String path, String authorization, boolean enforced)
            throws Exception {
        JwtAuthFilter filter = new JwtAuthFilter(new JwtVerifier(TestJwt.SECRET), policy, enforced);

        MockHttpServletRequest request = new MockHttpServletRequest(method, path);
        request.setRequestURI(path);
        if (authorization != null) {
            request.addHeader("Authorization", authorization);
        }
        MockHttpServletResponse response = new MockHttpServletResponse();

        // a fresh chain each call: MockFilterChain refuses to be invoked twice. Status 200 with
        // an empty body therefore means "the filter handed the request on to the handler".
        filter.doFilter(request, response, new MockFilterChain());

        return response;
    }

    private MockHttpServletResponse call(String method, String path, String authorization) throws Exception {
        return call(method, path, authorization, true);
    }

    private static String bearer(String token) {
        return "Bearer " + token;
    }

    @Test
    @DisplayName("no Authorization header: 401 'authentication required' on every protected route")
    void noHeaderIs401() throws Exception {
        String[] paths = {
                "/instance/all",
                "/instance/stop",
                "/instance/delete/1",
                "/assetcatalogue/delete/1",
                "/blackweb/delete/1",
                "/portcatalogue/delete/1",
                "/tshark/realtime/sse/getData",
                "/helper/log/show",
                "/helper/log/download"
        };
        for (String path : paths) {
            MockHttpServletResponse response = call("GET", path, null);
            assertEquals(401, response.getStatus(), path);
            assertEquals(NO_CREDENTIALS, response.getContentAsString(), path);
        }

        MockHttpServletResponse save = call("POST", "/instance/save", null);
        assertEquals(401, save.getStatus());
        assertEquals(NO_CREDENTIALS, save.getContentAsString());
    }

    @Test
    @DisplayName("a bad token is 401 'invalid or expired token' and never echoes the reason")
    void badTokenIs401() throws Exception {
        String[] tokens = {
                TestJwt.algNone(),
                TestJwt.algRs256(),
                TestJwt.expired(),
                TestJwt.withoutExp(),
                TestJwt.token("{\"alg\":\"HS256\"}", "{\"sub\":\"1\",\"role\":\"admin\",\"exp\":"
                        + TestJwt.soon() + "}", "wrong-secret"),
                "not-a-token"
        };
        for (String token : tokens) {
            MockHttpServletResponse response = call("GET", "/instance/all", bearer(token));
            assertEquals(401, response.getStatus(), token);
            assertEquals(BAD_TOKEN, response.getContentAsString(), token);
        }
    }

    @Test
    @DisplayName("a header that is not a Bearer token is 401, not a crash")
    void malformedHeaderIs401() throws Exception {
        assertEquals(401, call("GET", "/instance/all", "Basic YWRtaW46YWRtaW4=").getStatus());
        assertEquals(401, call("GET", "/instance/all", "Bearer").getStatus());
        assertEquals(BAD_TOKEN, call("GET", "/instance/all", "Bearer ").getContentAsString());
        assertEquals(401, call("GET", "/instance/all", "   ").getStatus());
        assertEquals(NO_CREDENTIALS, call("GET", "/instance/all", "   ").getContentAsString());
    }

    @Test
    @DisplayName("a normal user may read")
    void userMayRead() throws Exception {
        String[] reads = {
                "/instance/all",
                "/instance/up",
                "/instance/7",
                "/alert/all",
                "/alert/all/DTM",
                "/assetcatalogue/getAssetCatalogueList",
                "/assetcatalogue/getAssetDiscoveryAlerts",
                "/portcatalogue/getPortCatalogueList",
                "/config/all",
                "/config/all/dtm",
                "/statistics",
                "/tshark/getProcesses/1",
                "/tshark/status/3/1",
                "/tshark/statistics/getPackageIPv4Statistics",
                "/suricata/statistics/getDecoderStatistics",
                "/tshark/realtime/process",
                "/tshark/realtime/process/1"
        };
        for (String path : reads) {
            assertEquals(200, call("GET", path, bearer(TestJwt.user())).getStatus(), path);
        }
    }

    @Test
    @DisplayName("a normal user may not reach anything destructive: 403 'insufficient permissions'")
    void userMayNotWrite() throws Exception {
        String[] destructive = {
                "/instance/stop",
                "/instance/start",
                "/instance/toggle/1",
                "/instance/delete/1",
                "/instance/clearConfigCache",
                "/instance/clearAllConfigCache",
                "/assetcatalogue/delete/1",
                "/assetcatalogue/clearCache",
                "/portcatalogue/delete/1",
                "/blackweb/delete/1",
                "/blackwebcategory/delete/1",
                "/process/filter/delete/1",
                "/helper/ni/delete/local/tshark/eth0",
                "/alert/clearAll",
                "/tshark/start/3/1",
                "/tshark/stop/3",
                "/tshark/persistAll",
                "/tshark/realtime/sse/getData",
                "/tshark/realtime/sse/getDataStatus",
                "/tshark/realtime/stop",
                "/helper/log/show",
                "/helper/log/download",
                "/helper/util/sendKafkaCmdTest",
                "/helper/util/getLastMessagesForTopic/dtm-package",
                "/helper/util/getTopics",
                "/helper/ni/tshark",
                "/helper/ni/display/local/tshark",
                "/tshark/getInterfaces",
                "/tshark/getInterfaces/1"
        };
        for (String path : destructive) {
            MockHttpServletResponse response = call("GET", path, bearer(TestJwt.user()));
            assertEquals(403, response.getStatus(), path);
            assertEquals(FORBIDDEN, response.getContentAsString(), path);
        }

        for (String path : new String[]{"/instance/save", "/assetcatalogue/save", "/config/save",
                "/tshark/process/save", "/blackweb/upload/1"}) {
            assertEquals(403, call("POST", path, bearer(TestJwt.user())).getStatus(), path);
        }
    }

    @Test
    @DisplayName("an admin may reach the same routes")
    void adminMayWrite() throws Exception {
        assertEquals(200, call("GET", "/instance/stop", bearer(TestJwt.admin())).getStatus());
        assertEquals(200, call("GET", "/assetcatalogue/delete/1", bearer(TestJwt.admin())).getStatus());
        assertEquals(200, call("POST", "/instance/save", bearer(TestJwt.admin())).getStatus());
        assertEquals(200, call("GET", "/instance/all", bearer(TestJwt.admin())).getStatus());
    }

    @Test
    @DisplayName("an unlisted route needs admin, so a new route is closed until someone opens it")
    void unknownRouteNeedsAdmin() throws Exception {
        assertEquals(403, call("GET", "/some/route/added/next/week", bearer(TestJwt.user())).getStatus());
        assertEquals(403, call("GET", "/swagger-ui.html", bearer(TestJwt.user())).getStatus());
        assertEquals(200, call("GET", "/some/route/added/next/week", bearer(TestJwt.admin())).getStatus());
    }

    @Test
    @DisplayName("the health probe backend/start.sh polls stays open, and leaks nothing else")
    void healthIsPublic() throws Exception {
        assertEquals(200, call("GET", "/actuator/health", null).getStatus());
        assertEquals(200, call("GET", "/actuator/health/liveness", null).getStatus());
        assertEquals(401, call("GET", "/actuator/env", null).getStatus());
        assertEquals(401, call("GET", "/actuator", null).getStatus());
    }

    @Test
    @DisplayName("path tricks do not walk past the policy")
    void pathNormalisation() throws Exception {
        // DTM calls itself through ToolRemoteServiceImpl and produces the double slash
        assertEquals(403, call("GET", "//instance/stop", bearer(TestJwt.user())).getStatus());
        assertEquals(403, call("GET", "/instance/stop/", bearer(TestJwt.user())).getStatus());
        assertEquals(403, call("GET", "/instance/%73top", bearer(TestJwt.user())).getStatus());
        assertEquals(403, call("GET", "/instance/stop;jsessionid=x", bearer(TestJwt.user())).getStatus());
        assertEquals(403, call("GET", "/assetcatalogue//delete/1", bearer(TestJwt.user())).getStatus());
        // and the legitimate self-call still reads as a read
        assertEquals(200, call("GET", "//instance/up", bearer(TestJwt.user())).getStatus());
    }

    @Test
    @DisplayName("the context path is stripped before the policy sees the path")
    void contextPathIsStripped() throws Exception {
        JwtAuthFilter filter = new JwtAuthFilter(new JwtVerifier(TestJwt.SECRET), policy, true);

        MockHttpServletRequest request = new MockHttpServletRequest("GET", "/sphinx/dtm/instance/stop");
        request.setContextPath("/sphinx/dtm");
        request.setRequestURI("/sphinx/dtm/instance/stop");
        request.addHeader("Authorization", bearer(TestJwt.user()));
        MockHttpServletResponse response = new MockHttpServletResponse();

        filter.doFilter(request, response, new MockFilterChain());

        assertEquals(403, response.getStatus());
    }

    @Test
    @DisplayName("CORS preflight is let through: the browser never sends credentials on it")
    void preflightPassesThrough() throws Exception {
        JwtAuthFilter filter = new JwtAuthFilter(new JwtVerifier(TestJwt.SECRET), policy, true);

        MockHttpServletRequest request = new MockHttpServletRequest("OPTIONS", "/instance/save");
        request.setRequestURI("/instance/save");
        request.addHeader("Origin", "http://localhost:3000");
        request.addHeader("Access-Control-Request-Method", "POST");
        MockHttpServletResponse response = new MockHttpServletResponse();
        MockFilterChain chain = new MockFilterChain();

        filter.doFilter(request, response, chain);

        assertEquals(200, response.getStatus());
        assertNotNull(chain.getRequest(), "preflight must reach the CORS handling in Spring MVC");
    }

    @Test
    @DisplayName("AUTH_ENFORCED=false allows what it would have rejected, and says so")
    void notEnforcedAllows() throws Exception {
        assertEquals(200, call("GET", "/instance/delete/1", null, false).getStatus());
        assertEquals(200, call("GET", "/instance/delete/1", bearer(TestJwt.user()), false).getStatus());
        assertEquals(200, call("GET", "/instance/delete/1", bearer(TestJwt.algNone()), false).getStatus());
    }

    @Test
    @DisplayName("the verified caller is published to the handlers, and only when verified")
    void principalIsPublished() throws Exception {
        JwtAuthFilter filter = new JwtAuthFilter(new JwtVerifier(TestJwt.SECRET), policy, true);

        MockHttpServletRequest allowed = new MockHttpServletRequest("GET", "/instance/all");
        allowed.setRequestURI("/instance/all");
        allowed.addHeader("Authorization", bearer(TestJwt.admin()));
        filter.doFilter(allowed, new MockHttpServletResponse(), new MockFilterChain());
        assertNotNull(allowed.getAttribute(JwtAuthFilter.PRINCIPAL_ATTRIBUTE));

        MockHttpServletRequest rejected = new MockHttpServletRequest("GET", "/instance/all");
        rejected.setRequestURI("/instance/all");
        rejected.addHeader("Authorization", bearer(TestJwt.expired()));
        filter.doFilter(rejected, new MockHttpServletResponse(), new MockFilterChain());
        assertNull(rejected.getAttribute(JwtAuthFilter.PRINCIPAL_ATTRIBUTE));
    }
}
