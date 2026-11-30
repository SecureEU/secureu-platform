package ro.simavi.sphinx.auth;

/**
 * Raised for every way a bearer token can be unacceptable: malformed, wrong algorithm, bad
 * signature, missing or past {@code exp}.
 *
 * The message is for the server log only. AUTH-CONTRACT.md requires that the caller is told
 * nothing beyond "invalid or expired token" - never the parse error, the token or the secret.
 */
public class InvalidTokenException extends Exception {

    private static final long serialVersionUID = 1L;

    public InvalidTokenException(String message) {
        super(message);
    }

    public InvalidTokenException(String message, Throwable cause) {
        super(message, cause);
    }
}
