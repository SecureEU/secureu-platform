package ro.simavi.sphinx.auth;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Base64;

/**
 * HS256 bearer-token verification for the DTM and AD Spring applications.
 *
 * Deliberately hand-rolled on top of the JDK's {@link Mac} and the Jackson that both modules
 * already ship, rather than adding a JWT library:
 *
 *  - the algorithm is pinned to the literal "HS256" here (AUTH-CONTRACT.md), so there is no
 *    library API that could be talked into picking the algorithm out of the token itself -
 *    which is the "alg": "none" / RS256-confusion attack;
 *  - no new dependency on two Spring Boot 2.3 / Java 8 applications.
 *
 * The secret is the raw UTF-8 bytes of JWT_SECRET, matching the node `jsonwebtoken` signer at
 * frontend/lib/jwt.js. It is not hex-decoded, even though gen-secrets.sh happens to emit hex.
 */
public final class JwtVerifier {

    private static final String HMAC_SHA256 = "HmacSHA256";
    private static final String REQUIRED_ALG = "HS256";

    private static final ObjectMapper OBJECT_MAPPER = new ObjectMapper();

    private final byte[] secret;

    public JwtVerifier(String secret) {
        if (secret == null || secret.trim().isEmpty()) {
            throw new IllegalArgumentException("JWT secret must not be empty");
        }
        this.secret = secret.getBytes(StandardCharsets.UTF_8);
    }

    /**
     * @return the caller's claims when the token is signed with this secret, uses HS256 and has
     *         not expired.
     * @throws InvalidTokenException in every other case. The message is for the server log; it
     *         must never be handed back to the caller.
     */
    public AuthPrincipal verify(String token) throws InvalidTokenException {
        if (token == null || token.trim().isEmpty()) {
            throw new InvalidTokenException("empty token");
        }

        String[] parts = token.split("\\.", -1);
        if (parts.length != 3) {
            throw new InvalidTokenException("token does not have three dot-separated parts");
        }

        JsonNode header = parseJson(parts[0], "header");
        JsonNode alg = header.get("alg");
        if (alg == null || !alg.isTextual() || !REQUIRED_ALG.equals(alg.asText())) {
            // covers "none" and every RS*/ES* algorithm-confusion variant
            throw new InvalidTokenException("unsupported alg: " + (alg == null ? "<absent>" : alg.asText()));
        }

        byte[] expected = sign(parts[0] + "." + parts[1]);
        byte[] actual = decode(parts[2], "signature");
        if (!MessageDigest.isEqual(expected, actual)) {
            throw new InvalidTokenException("signature mismatch");
        }

        JsonNode payload = parseJson(parts[1], "payload");

        JsonNode exp = payload.get("exp");
        if (exp == null || !exp.isNumber()) {
            throw new InvalidTokenException("token has no numeric exp claim");
        }
        long expiresAt = exp.asLong();
        if (expiresAt <= System.currentTimeMillis() / 1000L) {
            throw new InvalidTokenException("token expired at " + expiresAt);
        }

        return new AuthPrincipal(text(payload, "sub"), text(payload, "email"), text(payload, "role"), expiresAt);
    }

    private byte[] sign(String signingInput) {
        try {
            Mac mac = Mac.getInstance(HMAC_SHA256);
            mac.init(new SecretKeySpec(secret, HMAC_SHA256));
            return mac.doFinal(signingInput.getBytes(StandardCharsets.US_ASCII));
        } catch (java.security.GeneralSecurityException e) {
            // HmacSHA256 is mandatory on every JRE; a failure here is a broken JVM, not bad input
            throw new IllegalStateException("HmacSHA256 is unavailable", e);
        }
    }

    private JsonNode parseJson(String segment, String what) throws InvalidTokenException {
        try {
            JsonNode node = OBJECT_MAPPER.readTree(decode(segment, what));
            if (node == null || !node.isObject()) {
                throw new InvalidTokenException("token " + what + " is not a JSON object");
            }
            return node;
        } catch (java.io.IOException e) {
            throw new InvalidTokenException("token " + what + " is not valid JSON", e);
        }
    }

    private byte[] decode(String segment, String what) throws InvalidTokenException {
        try {
            return Base64.getUrlDecoder().decode(segment);
        } catch (IllegalArgumentException e) {
            throw new InvalidTokenException("token " + what + " is not valid base64url", e);
        }
    }

    private static String text(JsonNode payload, String field) {
        JsonNode node = payload.get(field);
        return node == null || node.isNull() ? null : node.asText();
    }
}
