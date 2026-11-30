package ro.simavi.sphinx.ad.security;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockFilterChain;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import ro.simavi.sphinx.ad.TestJwt;
import ro.simavi.sphinx.auth.InvalidTokenException;
import ro.simavi.sphinx.auth.JwtAuthFilter;
import ro.simavi.sphinx.auth.JwtVerifier;
import ro.simavi.sphinx.auth.RoutePolicy;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * AUTH-CONTRACT.md for AD, through the real filter and route policy and with no Spring context -
 * AD's context tests cannot boot here (no Postgres, no HBase), so the auth behaviour is tested
 * where it can actually run.
 *
 * The three routes this exists for: /config/save and /update/reputation delete the C&C blacklist
 * and refetch it from a caller-supplied URL, /simulation/execute/{file} truncates adml_sflows
 * and adml_histograms.
 */
class AdAuthFilterTest {

    private static final String NO_CREDENTIALS = "{\"error\": \"authentication required\"}";
    private static final String BAD_TOKEN = "{\"error\": \"invalid or expired token\"}";
    private static final String FORBIDDEN = "{\"error\": \"insufficient permissions\"}";

    private final RoutePolicy policy = AdRoutePolicy.create();

    private MockHttpServletResponse call(String method, String path, String authorization, boolean enforced)
            throws Exception {
        JwtAuthFilter filter = new JwtAuthFilter(new JwtVerifier(TestJwt.SECRET), policy, enforced);

        MockHttpServletRequest request = new MockHttpServletRequest(method, path);
        request.setRequestURI(path);
        if (authorization != null) {
            request.addHeader("Authorization", authorization);
        }
        MockHttpServletResponse response = new MockHttpServletResponse();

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
    @DisplayName("no Authorization header: 401 'authentication required'")
    void noHeaderIs401() throws Exception {
        for (String path : new String[]{"/config/all", "/alert/getAlerts", "/component/list",
                "/simulation/execute/sflow.csv", "/component/disable/1"}) {
            MockHttpServletResponse response = call("GET", path, null);
            assertEquals(401, response.getStatus(), path);
            assertEquals(NO_CREDENTIALS, response.getContentAsString(), path);
        }

        for (String path : new String[]{"/config/save", "/update/reputation"}) {
            MockHttpServletResponse response = call("POST", path, null);
            assertEquals(401, response.getStatus(), path);
            assertEquals(NO_CREDENTIALS, response.getContentAsString(), path);
        }
    }

    @Test
    @DisplayName("alg:none, wrong secret and expired are all 401 'invalid or expired token'")
    void badTokenIs401() throws Exception {
        String wrongSecret = TestJwt.token("{\"alg\":\"HS256\"}",
                "{\"sub\":\"1\",\"role\":\"admin\",\"exp\":" + TestJwt.soon() + "}", "wrong-secret");

        for (String token : new String[]{TestJwt.algNone(), TestJwt.algRs256(), TestJwt.expired(),
                TestJwt.withoutExp(), wrongSecret, "garbage"}) {
            MockHttpServletResponse response = call("POST", "/update/reputation", bearer(token));
            assertEquals(401, response.getStatus(), token);
            assertEquals(BAD_TOKEN, response.getContentAsString(), token);
        }
    }

    @Test
    @DisplayName("a normal user may read AD's configuration, alerts and component list")
    void userMayRead() throws Exception {
        for (String path : new String[]{"/config/all", "/config/all/ad.adml.sflow", "/config/algorithmList",
                "/config/algorithmProperties", "/alert/getAlerts", "/simulation/getAlgorithmSimulationList",
                "/component/list", "/api/algorithms", "/grafana/config/api/datasources",
                "/grafana/config/api/datasources/export"}) {
            assertEquals(200, call("GET", path, bearer(TestJwt.user())).getStatus(), path);
        }
    }

    @Test
    @DisplayName("a normal user may not wipe the blacklist, truncate the tables or toggle components")
    void userMayNotWrite() throws Exception {
        String[] destructive = {
                "/simulation/execute/sflow.csv",
                "/component/disable/1",
                "/component/enable/1"
        };
        for (String path : destructive) {
            MockHttpServletResponse response = call("GET", path, bearer(TestJwt.user()));
            assertEquals(403, response.getStatus(), path);
            assertEquals(FORBIDDEN, response.getContentAsString(), path);
        }

        for (String path : new String[]{"/config/save", "/update/reputation"}) {
            MockHttpServletResponse response = call("POST", path, bearer(TestJwt.user()));
            assertEquals(403, response.getStatus(), path);
            assertEquals(FORBIDDEN, response.getContentAsString(), path);
        }
    }

    @Test
    @DisplayName("the same grafana path is a read on GET and admin-only on POST")
    void datasourcesIsMethodSensitive() throws Exception {
        assertEquals(200, call("GET", "/grafana/config/api/datasources", bearer(TestJwt.user())).getStatus());
        assertEquals(403, call("POST", "/grafana/config/api/datasources", bearer(TestJwt.user())).getStatus());
        assertEquals(200, call("POST", "/grafana/config/api/datasources", bearer(TestJwt.admin())).getStatus());
    }

    @Test
    @DisplayName("an admin may reach the destructive routes")
    void adminMayWrite() throws Exception {
        assertEquals(200, call("POST", "/update/reputation", bearer(TestJwt.admin())).getStatus());
        assertEquals(200, call("POST", "/config/save", bearer(TestJwt.admin())).getStatus());
        assertEquals(200, call("GET", "/simulation/execute/sflow.csv", bearer(TestJwt.admin())).getStatus());
    }

    @Test
    @DisplayName("an unlisted route needs admin")
    void unknownRouteNeedsAdmin() throws Exception {
        assertEquals(403, call("GET", "/statistics/anything", bearer(TestJwt.user())).getStatus());
        assertEquals(200, call("GET", "/statistics/anything", bearer(TestJwt.admin())).getStatus());
    }

    @Test
    @DisplayName("the health probe stays open; nothing else under /actuator does")
    void healthIsPublic() throws Exception {
        assertEquals(200, call("GET", "/actuator/health", null).getStatus());
        assertEquals(401, call("GET", "/actuator/env", null).getStatus());
    }

    @Test
    @DisplayName("path tricks do not walk past the policy")
    void pathNormalisation() throws Exception {
        assertEquals(403, call("GET", "//simulation/execute/sflow.csv", bearer(TestJwt.user())).getStatus());
        assertEquals(403, call("GET", "/simulation/execute/sflow.csv/", bearer(TestJwt.user())).getStatus());
        assertEquals(403, call("POST", "/update/reputation;x=1", bearer(TestJwt.user())).getStatus());
    }

    @Test
    @DisplayName("AUTH_ENFORCED=false allows what it would have rejected")
    void notEnforcedAllows() throws Exception {
        assertEquals(200, call("POST", "/update/reputation", null, false).getStatus());
        assertEquals(200, call("POST", "/update/reputation", bearer(TestJwt.user()), false).getStatus());
    }

    @Test
    @DisplayName("the verifier pins HS256 and the deployment secret")
    void verifierPinsAlgorithmAndSecret() throws Exception {
        JwtVerifier verifier = new JwtVerifier(TestJwt.SECRET);

        assertTrue(verifier.verify(TestJwt.admin()).isAdmin());
        assertFalse(verifier.verify(TestJwt.user()).isAdmin());
        assertThrows(InvalidTokenException.class, () -> verifier.verify(TestJwt.algNone()));
        assertThrows(InvalidTokenException.class, () -> verifier.verify(TestJwt.algRs256()));
        assertThrows(InvalidTokenException.class, () -> verifier.verify(TestJwt.expired()));
        assertThrows(IllegalArgumentException.class, () -> new JwtVerifier(""));
    }
}
