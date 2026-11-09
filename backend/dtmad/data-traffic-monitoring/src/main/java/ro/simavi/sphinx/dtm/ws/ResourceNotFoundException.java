package ro.simavi.sphinx.dtm.ws;

/**
 * Thrown when a request names an entity (instance, process, alert, ...) that does not exist.
 * Mapped to HTTP 404 by {@link ApiExceptionHandler}.
 */
public class ResourceNotFoundException extends RuntimeException {

    public ResourceNotFoundException(String message) {
        super(message);
    }

    public static ResourceNotFoundException of(String what, Object id) {
        return new ResourceNotFoundException(what + " not found: " + id);
    }
}
