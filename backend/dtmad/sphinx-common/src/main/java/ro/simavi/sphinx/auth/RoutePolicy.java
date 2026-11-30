package ro.simavi.sphinx.auth;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.regex.Pattern;

/**
 * Which access level a request path needs.
 *
 * Fails closed on purpose: a path that matches nothing needs {@code admin}. Forgetting to list a
 * read route costs a normal user a 403 that an admin can still work around; forgetting to list a
 * destructive one would leave it open to every logged-in user, which is the hole this change
 * exists to close. Each application builds its own instance - see DtmRoutePolicy / AdRoutePolicy.
 *
 * Paths handed to {@link #classify} are servlet lookup paths (the context path is already gone)
 * and are normalised first, because DTM calls itself and produces paths such as
 * {@code //instance/up}.
 */
public final class RoutePolicy {

    public enum Access {
        /** No token at all - health probes only. */
        PUBLIC,
        /** Any valid token. */
        USER,
        /** A valid token whose role is exactly "admin". */
        ADMIN
    }

    private enum Kind { EXACT, PREFIX, REGEX }

    private static final class Rule {
        private final Access access;
        private final Kind kind;
        private final String value;
        private final Pattern pattern;
        private final String method;

        private Rule(Access access, Kind kind, String value, String method) {
            this.access = access;
            this.kind = kind;
            this.value = value;
            this.pattern = kind == Kind.REGEX ? Pattern.compile(value) : null;
            this.method = method;
        }

        private boolean matches(String method, String path) {
            if (this.method != null && !this.method.equals(method)) {
                return false;
            }
            switch (kind) {
                case EXACT:
                    return value.equals(path);
                case PREFIX:
                    return path.startsWith(value);
                case REGEX:
                    return pattern.matcher(path).matches();
                default:
                    return false;
            }
        }
    }

    private final List<Rule> rules;

    private RoutePolicy(List<Rule> rules) {
        this.rules = Collections.unmodifiableList(new ArrayList<>(rules));
    }

    public Access classify(String method, String rawPath) {
        String path = normalize(rawPath);
        String verb = method == null ? "" : method.toUpperCase(Locale.ROOT);
        for (Rule rule : rules) {
            if (rule.matches(verb, path)) {
                return rule.access;
            }
        }
        return Access.ADMIN;
    }

    /**
     * Collapses repeated slashes and drops a trailing slash, so {@code //instance/stop} and
     * {@code /instance/stop/} cannot walk past a rule that {@code /instance/stop} matches.
     */
    public static String normalize(String rawPath) {
        if (rawPath == null || rawPath.isEmpty()) {
            return "/";
        }
        StringBuilder sb = new StringBuilder(rawPath.length() + 1);
        if (rawPath.charAt(0) != '/') {
            sb.append('/');
        }
        char previous = 0;
        for (int i = 0; i < rawPath.length(); i++) {
            char c = rawPath.charAt(i);
            if (c == '/' && previous == '/') {
                continue;
            }
            sb.append(c);
            previous = c;
        }
        while (sb.length() > 1 && sb.charAt(sb.length() - 1) == '/') {
            sb.setLength(sb.length() - 1);
        }
        return sb.toString();
    }

    public static Builder builder() {
        return new Builder();
    }

    public static final class Builder {

        private final List<Rule> rules = new ArrayList<>();

        /** Reachable with no token at all. Health probes only - nothing that leaks state. */
        public Builder publicPath(String... paths) {
            return add(Access.PUBLIC, Kind.EXACT, null, paths);
        }

        public Builder publicPrefix(String... prefixes) {
            return add(Access.PUBLIC, Kind.PREFIX, null, prefixes);
        }

        /** Read-only route: any valid token, any method. */
        public Builder read(String... paths) {
            return add(Access.USER, Kind.EXACT, null, paths);
        }

        public Builder readPrefix(String... prefixes) {
            return add(Access.USER, Kind.PREFIX, null, prefixes);
        }

        public Builder readRegex(String... regexes) {
            return add(Access.USER, Kind.REGEX, null, regexes);
        }

        /** Read-only for one verb - used where the same path also answers a writing verb. */
        public Builder readForMethod(String method, String... paths) {
            return add(Access.USER, Kind.EXACT, method.toUpperCase(Locale.ROOT), paths);
        }

        private Builder add(Access access, Kind kind, String method, String... values) {
            for (String value : Arrays.asList(values)) {
                rules.add(new Rule(access, kind, value, method));
            }
            return this;
        }

        public RoutePolicy build() {
            return new RoutePolicy(rules);
        }
    }
}
