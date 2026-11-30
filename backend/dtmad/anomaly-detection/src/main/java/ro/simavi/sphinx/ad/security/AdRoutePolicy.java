package ro.simavi.sphinx.ad.security;

import ro.simavi.sphinx.auth.RoutePolicy;

/**
 * AD's half of AUTH-CONTRACT.md.
 *
 * Only reads are listed; {@link RoutePolicy} defaults everything else to admin. That covers the
 * three routes this change exists for:
 *   /config/save and /update/reputation  - wipe the C&C blacklist and refetch it from a
 *                                          caller-supplied URL (ReputationServiceImpl:134,137,283)
 *   /simulation/execute/{file}           - truncates adml_sflows and adml_histograms
 *                                          (SimulationServiceImpl:380)
 *
 * Paths are servlet lookup paths: the /sphinx/ad context path is already stripped.
 */
final class AdRoutePolicy {

    private AdRoutePolicy() {
    }

    static RoutePolicy create() {
        return RoutePolicy.builder()
                .publicPath("/actuator/health")
                .publicPrefix("/actuator/health/")

                // configuration - reads only
                .read("/config/all", "/config/algorithmList", "/config/algorithmProperties")
                .readPrefix("/config/all/")

                // alerts, simulations listing, component listing, grafana algorithm listing
                .read("/alert/getAlerts", "/simulation/getAlgorithmSimulationList", "/component/list",
                        "/api/algorithms")

                // grafana datasources: GET reads and exports, POST uploads a new datasource and
                // is therefore admin - same path, different verb.
                .readForMethod("GET", "/grafana/config/api/datasources",
                        "/grafana/config/api/datasources/export")

                .build();
    }
}
