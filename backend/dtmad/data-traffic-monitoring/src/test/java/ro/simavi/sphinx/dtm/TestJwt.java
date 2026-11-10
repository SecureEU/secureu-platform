package ro.simavi.sphinx.dtm;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.util.Base64;

/**
 * Mints tokens the way frontend/lib/jwt.js does, so the verifier is tested against what the
 * dashboard actually sends - and against the forgeries it must refuse.
 */
public final class TestJwt {

    public static final String SECRET = "6f1c0b1a9d4e7f2a3b5c8d0e1f2a3b4c5d6e7f8091a2b3c4d5e6f708192a3b4c";

    private TestJwt() {
    }

    public static String admin() {
        return token("{\"sub\":\"653f0a\",\"email\":\"admin@secureu.test\",\"role\":\"admin\",\"exp\":" + soon() + "}");
    }

    public static String user() {
        return token("{\"sub\":\"653f0b\",\"email\":\"analyst@secureu.test\",\"role\":\"user\",\"exp\":" + soon() + "}");
    }

    public static String expired() {
        return token("{\"sub\":\"653f0b\",\"email\":\"analyst@secureu.test\",\"role\":\"admin\",\"exp\":"
                + (System.currentTimeMillis() / 1000L - 60) + "}");
    }

    public static String withoutExp() {
        return token("{\"sub\":\"653f0b\",\"email\":\"analyst@secureu.test\",\"role\":\"admin\"}");
    }

    public static String token(String payloadJson) {
        return token("{\"alg\":\"HS256\",\"typ\":\"JWT\"}", payloadJson, SECRET);
    }

    public static String token(String headerJson, String payloadJson, String secret) {
        String signingInput = base64(headerJson) + "." + base64(payloadJson);
        return signingInput + "." + encode(hmac(signingInput, secret));
    }

    /** A token whose header says alg:none and which carries no signature at all. */
    public static String algNone() {
        return base64("{\"alg\":\"none\",\"typ\":\"JWT\"}")
                + "." + base64("{\"sub\":\"653f0b\",\"role\":\"admin\",\"exp\":" + soon() + "}")
                + ".";
    }

    /**
     * The algorithm-confusion variant: an HS256 signature, but the header claims RS256 so a
     * library that trusts the header would try to verify it as a public-key signature.
     */
    public static String algRs256() {
        return token("{\"alg\":\"RS256\",\"typ\":\"JWT\"}",
                "{\"sub\":\"653f0b\",\"role\":\"admin\",\"exp\":" + soon() + "}", SECRET);
    }

    public static long soon() {
        return System.currentTimeMillis() / 1000L + 900;
    }

    private static byte[] hmac(String signingInput, String secret) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
            return mac.doFinal(signingInput.getBytes(StandardCharsets.US_ASCII));
        } catch (java.security.GeneralSecurityException e) {
            throw new IllegalStateException(e);
        }
    }

    private static String base64(String json) {
        return encode(json.getBytes(StandardCharsets.UTF_8));
    }

    private static String encode(byte[] bytes) {
        return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
    }
}
