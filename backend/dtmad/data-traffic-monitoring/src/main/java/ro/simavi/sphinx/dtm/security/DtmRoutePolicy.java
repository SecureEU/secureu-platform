package ro.simavi.sphinx.dtm.security;

import ro.simavi.sphinx.auth.RoutePolicy;

/**
 * DTM's half of AUTH-CONTRACT.md: which of the ~120 routes a normal user may call.
 *
 * Only reads are listed. Everything else - saves, deletes (several of which are exposed as GET,
 * see the follow-up list in the change report), cache resets, capture start/stop, the realtime
 * packet tap, the log download and the Kafka test command - falls through to admin, because
 * {@link RoutePolicy} defaults to admin for anything unlisted. A route added later is therefore
 * closed until someone decides otherwise.
 *
 * Paths are servlet lookup paths: the /sphinx/dtm context path is already stripped.
 */
final class DtmRoutePolicy {

    private DtmRoutePolicy() {
    }

    static RoutePolicy create() {
        return RoutePolicy.builder()
                // Polled by backend/start.sh before it starts AD. show-details=never, so it is
                // liveness and nothing else.
                .publicPath("/actuator/health")
                .publicPrefix("/actuator/health/")

                // instance
                .read("/instance/up", "/instance/all")
                .readRegex("^/instance/\\d+$")

                // alerts
                .read("/alert/all", "/alert/getAlerts")
                .readPrefix("/alert/all/")

                // catalogues (the detection rule sets) - reads only
                .read("/assetcatalogue/getAssetCatalogueList",
                        "/assetcatalogue/getAssetDiscoveryAlerts",
                        "/assetcatalogue/getAssetCatalogue",
                        "/portcatalogue/getPortCatalogueList",
                        "/portcatalogue/getPortDiscoveryAlerts",
                        "/blackwebcategory/list",
                        "/process/filter/all")
                .readRegex("^/assetcatalogue/\\d+$",
                        "^/portcatalogue/\\d+$",
                        "^/blackweb/\\d+$",
                        "^/blackwebcategory/\\d+$",
                        "^/process/filter/\\d+$")
                .readPrefix("/blackweb/list/")

                // configuration - reads only; /config/save is admin
                .read("/config/all")
                .readPrefix("/config/all/")

                // statistics
                .read("/statistics",
                        "/instance/statistics",
                        "/suricata/statistics/getDecoderStatistics",
                        "/suricata/statistics/getDecoderPerInstanceStatistics")
                .readPrefix("/tshark/statistics/")

                // tshark / suricata status reads, local and per-instance. The {instanceId} is a
                // database row id, not a caller-supplied URL - the row is written by
                // /instance/save, which is admin-only.
                .read("/tshark/up", "/tshark/getFields", "/tshark/getProcesses", "/suricata/getProcesses")
                .readPrefix("/tshark/getProcesses/", "/tshark/status/", "/tshark/metric/",
                        "/suricata/getProcesses/", "/suricata/status/", "/suricata/metric/")

                // realtime capture: the process read only. Both /sse/* routes allocate an
                // unbounded SseEmitter (TsharkRealtimeController:103,120) and /sse/getData is the
                // live packet tap, so they stay admin along with start/stop/touch.
                .read("/tshark/realtime/getFields", "/tshark/realtime/process")
                .readPrefix("/tshark/realtime/process/")

                // grafana datasource queries - POST, but read-only
                .readPrefix("/assetcatalogue/getAssetCatalogue/",
                        "/api/getMassiveDataProcessingAlertList/",
                        "/api/getBlackWebAlertList/")

                // Deliberately NOT listed as reads, so they need admin:
                //   /helper/util/*                 - getLastMessagesForTopic reads 100 messages
                //                                    off any Kafka topic, dtm-package included,
                //                                    which is the packet tap by another door;
                //                                    sendKafkaCmdTest publishes.
                //   /helper/log/show, /download    - the log file is a credential-grade artefact
                //   /helper/ni/{tool}, /ni/display - enumerating interfaces runs the capture tool
                //   /tshark/getInterfaces[/{id}]   - same
                // None of these has a dashboard caller, so admin-only costs the product nothing.

                .build();
    }
}
