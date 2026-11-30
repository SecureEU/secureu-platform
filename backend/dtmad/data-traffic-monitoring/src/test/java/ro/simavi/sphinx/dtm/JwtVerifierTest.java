package ro.simavi.sphinx.dtm;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import ro.simavi.sphinx.auth.AuthPrincipal;
import ro.simavi.sphinx.auth.InvalidTokenException;
import ro.simavi.sphinx.auth.JwtVerifier;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * The token half of AUTH-CONTRACT.md: HS256 only, signature checked against JWT_SECRET, exp
 * enforced. These run without a Spring context, like the rest of this module's suite.
 */
class JwtVerifierTest {

    private final JwtVerifier verifier = new JwtVerifier(TestJwt.SECRET);

    @Test
    @DisplayName("a token minted by the dashboard is accepted and its claims are read")
    void acceptsValidToken() throws Exception {
        AuthPrincipal principal = verifier.verify(TestJwt.admin());

        assertEquals("653f0a", principal.getSubject());
        assertEquals("admin@secureu.test", principal.getEmail());
        assertEquals("admin", principal.getRole());
        assertTrue(principal.isAdmin());
    }

    @Test
    @DisplayName("anything that is not exactly the admin role is a normal user")
    void nonAdminRoleIsNotAdmin() throws Exception {
        assertFalse(verifier.verify(TestJwt.user()).isAdmin());
        assertFalse(verifier.verify(TestJwt.token(
                "{\"sub\":\"1\",\"role\":\"Admin\",\"exp\":" + TestJwt.soon() + "}")).isAdmin());
        assertFalse(verifier.verify(TestJwt.token(
                "{\"sub\":\"1\",\"exp\":" + TestJwt.soon() + "}")).isAdmin());
    }

    @Test
    @DisplayName("alg: none is rejected even though its signature is empty and 'matches'")
    void rejectsAlgNone() {
        assertThrows(InvalidTokenException.class, () -> verifier.verify(TestJwt.algNone()));
    }

    @Test
    @DisplayName("an HS256 signature wearing an RS256 header is rejected (algorithm confusion)")
    void rejectsAlgConfusion() {
        assertThrows(InvalidTokenException.class, () -> verifier.verify(TestJwt.algRs256()));
    }

    @Test
    @DisplayName("a token signed with a different secret is rejected")
    void rejectsWrongSecret() {
        String forged = TestJwt.token("{\"alg\":\"HS256\",\"typ\":\"JWT\"}",
                "{\"sub\":\"1\",\"role\":\"admin\",\"exp\":" + TestJwt.soon() + "}",
                "not-the-deployment-secret");

        assertThrows(InvalidTokenException.class, () -> verifier.verify(forged));
    }

    @Test
    @DisplayName("an expired token is rejected")
    void rejectsExpired() {
        assertThrows(InvalidTokenException.class, () -> verifier.verify(TestJwt.expired()));
    }

    @Test
    @DisplayName("a token with no exp claim is rejected rather than treated as eternal")
    void rejectsMissingExp() {
        assertThrows(InvalidTokenException.class, () -> verifier.verify(TestJwt.withoutExp()));
    }

    @Test
    @DisplayName("editing the payload of a valid token invalidates it")
    void rejectsTamperedPayload() {
        String valid = TestJwt.user();
        String[] parts = valid.split("\\.");
        String tampered = parts[0] + "."
                + java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(
                        ("{\"sub\":\"653f0b\",\"role\":\"admin\",\"exp\":" + TestJwt.soon() + "}").getBytes())
                + "." + parts[2];

        assertThrows(InvalidTokenException.class, () -> verifier.verify(tampered));
    }

    @Test
    @DisplayName("malformed input is rejected, not crashed on")
    void rejectsMalformed() {
        assertThrows(InvalidTokenException.class, () -> verifier.verify(null));
        assertThrows(InvalidTokenException.class, () -> verifier.verify(""));
        assertThrows(InvalidTokenException.class, () -> verifier.verify("not-a-token"));
        assertThrows(InvalidTokenException.class, () -> verifier.verify("a.b"));
        assertThrows(InvalidTokenException.class, () -> verifier.verify("a.b.c.d"));
        assertThrows(InvalidTokenException.class, () -> verifier.verify("!!!.!!!.!!!"));
        assertThrows(InvalidTokenException.class, () -> verifier.verify("e30.e30.e30"));
    }

    @Test
    @DisplayName("an empty secret is a configuration error, not a usable verifier")
    void refusesEmptySecret() {
        assertThrows(IllegalArgumentException.class, () -> new JwtVerifier(""));
        assertThrows(IllegalArgumentException.class, () -> new JwtVerifier("   "));
        assertThrows(IllegalArgumentException.class, () -> new JwtVerifier(null));
    }
}
