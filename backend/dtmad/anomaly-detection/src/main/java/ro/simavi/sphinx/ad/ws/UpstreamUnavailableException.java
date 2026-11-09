package ro.simavi.sphinx.ad.ws;

/**
 * Thrown when an external component AD depends on (Grafana, ...) cannot be reached.
 * Mapped to HTTP 502 by {@link ApiExceptionHandler} - the request itself was fine.
 */
public class UpstreamUnavailableException extends RuntimeException {

    public UpstreamUnavailableException(String message) {
        super(message);
    }
}
