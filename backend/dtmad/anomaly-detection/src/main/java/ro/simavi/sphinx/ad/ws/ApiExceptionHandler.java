package ro.simavi.sphinx.ad.ws;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.dao.EmptyResultDataAccessException;
import org.springframework.dao.IncorrectResultSizeDataAccessException;
import org.springframework.dao.InvalidDataAccessApiUsageException;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.context.request.ServletWebRequest;
import org.springframework.web.context.request.WebRequest;
import org.springframework.web.multipart.MaxUploadSizeExceededException;
import org.springframework.web.servlet.mvc.method.annotation.ResponseEntityExceptionHandler;

import javax.validation.ConstraintViolation;
import javax.validation.ConstraintViolationException;
import java.sql.SQLException;
import java.time.LocalDateTime;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.NoSuchElementException;
import java.util.stream.Collectors;

/**
 * Turns the exceptions that used to escape the controllers as HTTP 500 into problem details with
 * the right status code. The body keeps the shape Spring Boot's own error page uses
 * (timestamp/status/error/message/path) so existing clients do not have to change; the only
 * difference is that "message" is now filled in with a safe, caller-facing explanation.
 *
 * It extends {@link ResponseEntityExceptionHandler} on purpose: that base class keeps Spring MVC's
 * own statuses (405, 406, 415, 400 on an unreadable body, ...) intact, so the catch-all below
 * cannot turn them into 500s. Nothing derived from an exception's own message or stack trace is
 * returned for unexpected failures - those are logged server side and answered with a generic 500.
 */
@RestControllerAdvice
public class ApiExceptionHandler extends ResponseEntityExceptionHandler {

    private static final Logger logger = LoggerFactory.getLogger(ApiExceptionHandler.class);

    @ExceptionHandler({ResourceNotFoundException.class, NoSuchElementException.class,
            EmptyResultDataAccessException.class})
    public ResponseEntity<Object> handleNotFound(Exception ex, WebRequest request) {
        logger.warn("404 {} : {}", path(request), ex.toString());
        return problem(HttpStatus.NOT_FOUND, "The requested resource does not exist", request);
    }

    @ExceptionHandler(ConstraintViolationException.class)
    public ResponseEntity<Object> handleConstraintViolation(ConstraintViolationException ex,
                                                            WebRequest request) {
        String details = ex.getConstraintViolations().stream()
                .map(ApiExceptionHandler::describe)
                .collect(Collectors.joining("; "));
        logger.warn("400 {} : constraint violation [{}]", path(request), details);
        return problem(HttpStatus.BAD_REQUEST, "Invalid request parameter: " + details, request);
    }

    @ExceptionHandler({IllegalArgumentException.class, InvalidDataAccessApiUsageException.class})
    public ResponseEntity<Object> handleIllegalArgument(Exception ex, WebRequest request) {
        logger.warn("400 {} : {}", path(request), ex.toString());
        return problem(HttpStatus.BAD_REQUEST, "One or more request parameters are out of range",
                request);
    }

    @ExceptionHandler(UpstreamUnavailableException.class)
    public ResponseEntity<Object> handleUpstream(UpstreamUnavailableException ex, WebRequest request) {
        logger.warn("502 {} : {}", path(request), ex.getMessage());
        return problem(HttpStatus.BAD_GATEWAY, "A component this endpoint depends on is unavailable",
                request);
    }

    @ExceptionHandler(MaxUploadSizeExceededException.class)
    public ResponseEntity<Object> handleTooLarge(MaxUploadSizeExceededException ex, WebRequest request) {
        return problem(HttpStatus.PAYLOAD_TOO_LARGE, "Uploaded file is too large", request);
    }

    @ExceptionHandler(IncorrectResultSizeDataAccessException.class)
    public ResponseEntity<Object> handleAmbiguous(IncorrectResultSizeDataAccessException ex,
                                                   WebRequest request) {
        logger.error("409 {} : stored data is ambiguous : {}", path(request), ex.toString());
        return problem(HttpStatus.CONFLICT,
                "The stored data is ambiguous for this request; resolve the duplicates first",
                request);
    }

    @ExceptionHandler(DataIntegrityViolationException.class)
    public ResponseEntity<Object> handleConflict(DataIntegrityViolationException ex, WebRequest request) {
        logger.warn("409 {} : {}", path(request), ex.getClass().getSimpleName());
        return problem(HttpStatus.CONFLICT, "The value conflicts with data already stored", request);
    }

    @ExceptionHandler(Exception.class)
    public ResponseEntity<Object> handleUnexpected(Exception ex, WebRequest request) {
        // Hibernate flushes inserts at commit, so a unique-key clash or an over-long/!UTF-8
        // value surfaces as JpaSystemException well after the repository call returned. Those
        // are caller errors, not server faults, so the SQLState decides the status.
        String sqlState = sqlState(ex);
        if (sqlState != null && sqlState.startsWith("23")) {
            logger.warn("409 {} : SQLState {}", path(request), sqlState);
            return problem(HttpStatus.CONFLICT, "The value conflicts with data already stored",
                    request);
        }
        if (sqlState != null && sqlState.startsWith("22")) {
            logger.warn("400 {} : SQLState {}", path(request), sqlState);
            return problem(HttpStatus.BAD_REQUEST,
                    "A field value is too long or contains characters the database rejects",
                    request);
        }
        logger.error("500 " + path(request), ex);
        return problem(HttpStatus.INTERNAL_SERVER_ERROR, "Internal server error", request);
    }

    /** First SQLState in the cause chain, or null when the failure was not database related. */
    private static String sqlState(Throwable ex) {
        for (Throwable t = ex; t != null && t != t.getCause(); t = t.getCause()) {
            if (t instanceof SQLException) {
                String state = ((SQLException) t).getSQLState();
                if (state != null) {
                    return state;
                }
            }
        }
        return null;
    }

    /** Field-level detail for a rejected @Valid body. */
    @Override
    protected ResponseEntity<Object> handleMethodArgumentNotValid(MethodArgumentNotValidException ex,
                                                                  HttpHeaders headers,
                                                                  HttpStatus status,
                                                                  WebRequest request) {
        String details = ex.getBindingResult().getFieldErrors().stream()
                .map(e -> e.getField() + " " + e.getDefaultMessage())
                .collect(Collectors.joining("; "));
        logger.warn("400 {} : invalid body [{}]", path(request), details);
        return problem(HttpStatus.BAD_REQUEST, "Invalid request body: " + details, request);
    }

    /** Give every status Spring MVC itself decided the same problem-details body. */
    @Override
    protected ResponseEntity<Object> handleExceptionInternal(Exception ex, Object body,
                                                             HttpHeaders headers, HttpStatus status,
                                                             WebRequest request) {
        if (body != null || status.is5xxServerError()) {
            if (status.is5xxServerError()) {
                logger.error(status.value() + " " + path(request), ex);
            }
            return super.handleExceptionInternal(ex, body, headers, status, request);
        }
        logger.warn("{} {} : {}", status.value(), path(request), ex.getClass().getSimpleName());
        return super.handleExceptionInternal(ex, problemBody(status, reason(status, ex), request),
                headers, status, request);
    }

    private static String reason(HttpStatus status, Exception ex) {
        if (status == HttpStatus.UNSUPPORTED_MEDIA_TYPE) {
            return "Content-Type must be application/json";
        }
        if (status == HttpStatus.METHOD_NOT_ALLOWED) {
            return "HTTP method is not allowed on this resource";
        }
        if (status == HttpStatus.BAD_REQUEST) {
            return "Request body or parameter could not be parsed";
        }
        return status.getReasonPhrase();
    }

    private static String describe(ConstraintViolation<?> violation) {
        return violation.getPropertyPath() + " " + violation.getMessage();
    }

    private static String path(WebRequest request) {
        if (request instanceof ServletWebRequest) {
            return ((ServletWebRequest) request).getRequest().getRequestURI();
        }
        return request.getDescription(false);
    }

    private static ResponseEntity<Object> problem(HttpStatus status, String message, WebRequest request) {
        return ResponseEntity.status(status).body(problemBody(status, message, request));
    }

    private static Map<String, Object> problemBody(HttpStatus status, String message, WebRequest request) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("timestamp", LocalDateTime.now().toString());
        body.put("status", status.value());
        body.put("error", status.getReasonPhrase());
        body.put("message", message);
        body.put("path", path(request));
        return body;
    }
}
