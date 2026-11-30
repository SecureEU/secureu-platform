package ro.simavi.sphinx.auth;

/**
 * The claims AUTH-CONTRACT.md defines, as minted by
 * frontend/app/api/v1/auth/login/route.js: sub, email, role, exp.
 */
public final class AuthPrincipal {

    public static final String ROLE_ADMIN = "admin";

    private final String subject;
    private final String email;
    private final String role;
    private final long expiresAtEpochSeconds;

    public AuthPrincipal(String subject, String email, String role, long expiresAtEpochSeconds) {
        this.subject = subject;
        this.email = email;
        this.role = role;
        this.expiresAtEpochSeconds = expiresAtEpochSeconds;
    }

    public String getSubject() {
        return subject;
    }

    public String getEmail() {
        return email;
    }

    public String getRole() {
        return role;
    }

    public long getExpiresAtEpochSeconds() {
        return expiresAtEpochSeconds;
    }

    /** The contract treats anything that is not exactly "admin" as a normal user. */
    public boolean isAdmin() {
        return ROLE_ADMIN.equals(role);
    }

    @Override
    public String toString() {
        // deliberately no token and no secret - this ends up in log lines
        return "AuthPrincipal{sub=" + subject + ", role=" + role + "}";
    }
}
