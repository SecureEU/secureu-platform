package opensearchservice_test

// Regression tests for the "registered agent, zero alerts" failure mode.
//
// The alert search used to ignore the indexer's HTTP status and the _shards
// block, so an indexer that answered 401 (stale INDEXER_PASSWORD), answered
// with a non-JSON body, or answered 200 while every shard of wazuh-alerts-*
// failed to execute the query was indistinguishable from an empty index. The
// dashboard showed "0 alerts" and nothing was logged.
//
// Stats() is used as the probe because it reaches the HTTP layer without
// touching any repository.

import (
	"SEUXDR/manager/api/opensearchservice"
	conf "SEUXDR/manager/config"
	"SEUXDR/manager/helpers"
	"SEUXDR/manager/logging"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"
)

func TestMain(m *testing.M) {
	// Other manager packages do the same: the config and the log paths are
	// relative to manager/.
	_ = os.Chdir("../../")
	_ = os.MkdirAll("logs", 0o755)
	os.Exit(m.Run())
}

func newServiceAgainst(t *testing.T, handler http.HandlerFunc) opensearchservice.OpenSearchService {
	t.Helper()

	srv := httptest.NewServer(handler)
	t.Cleanup(srv.Close)

	cfg := conf.Configuration{}
	cfg.WAZUH.URL = srv.URL + "/_search/?size=10000"
	cfg.WAZUH.USERNAME = "admin"
	cfg.WAZUH.PASSWORD = "secret"

	logger := logging.NewEULogger("opensearch-test", "logs/opensearch_test.log")

	// Stats() never touches the repositories, so nil is safe here and keeps
	// the test about the HTTP contract.
	return opensearchservice.NewOpenSearhcService(nil, nil, nil, srv.Client(), cfg, logger)
}

func statsQuery() helpers.LogQuery {
	return helpers.LogQuery{
		Query: helpers.LogQueryDetails{
			OrgID:          "1",
			TimestampRange: helpers.TimestampRange{GTE: "now-1d", LTE: "now"},
		},
	}
}

func TestStatsFailsOnIndexerUnauthorized(t *testing.T) {
	svc := newServiceAgainst(t, func(w http.ResponseWriter, r *http.Request) {
		// Exactly what the Wazuh indexer answers with empty credentials.
		w.WriteHeader(http.StatusUnauthorized)
		_, _ = w.Write([]byte("Unauthorized"))
	})

	stats, err := svc.Stats(statsQuery())
	if err == nil {
		t.Fatalf("a 401 from the indexer was reported as success: %+v", stats)
	}
	if !strings.Contains(err.Error(), "401") {
		t.Errorf("error should name the status, got %q", err)
	}
}

func TestStatsFailsOnIndexerServerError(t *testing.T) {
	svc := newServiceAgainst(t, func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusServiceUnavailable)
		_, _ = w.Write([]byte(`{"error":{"type":"cluster_block_exception"},"status":503}`))
	})

	if _, err := svc.Stats(statsQuery()); err == nil {
		t.Fatal("a 503 from the indexer was reported as success")
	}
}

func TestStatsFailsOnUndecodableBody(t *testing.T) {
	svc := newServiceAgainst(t, func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte("<html>proxy error</html>"))
	})

	if _, err := svc.Stats(statsQuery()); err == nil {
		t.Fatal("a non-JSON 200 body was reported as success")
	}
}

// TestStatsFailsWhenEveryShardFailed is the production case: OpenSearch
// answers 200, hits is empty, and the only evidence is _shards.failed.
func TestStatsFailsWhenEveryShardFailed(t *testing.T) {
	svc := newServiceAgainst(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{
			"took": 3,
			"timed_out": false,
			"_shards": {"total": 5, "successful": 0, "skipped": 0, "failed": 5,
				"failures": [{"shard":0,"index":"wazuh-alerts-4.x-2026.11.09",
					"reason":{"type":"parse_exception","reason":"failed to parse date field [not-a-date]"}}]},
			"hits": {"total": {"value": 0, "relation": "eq"}, "hits": []}
		}`))
	})

	stats, err := svc.Stats(statsQuery())
	if err == nil {
		t.Fatalf("a search that failed on every shard was reported as 0 alerts: %+v", stats)
	}
	if !strings.Contains(err.Error(), "shard") {
		t.Errorf("error should mention the shard failure, got %q", err)
	}
}

// TestStatsFailsWhenTheAlertIndexFails is the discriminating case: most shards
// succeeded and no hits came back, but one of the failures is on the alert
// index itself, so the empty result cannot be trusted.
func TestStatsFailsWhenTheAlertIndexFails(t *testing.T) {
	svc := newServiceAgainst(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{
			"took": 4,
			"timed_out": false,
			"_shards": {"total": 23, "successful": 18, "skipped": 0, "failed": 5,
				"failures": [
					{"shard":0,"index":".kibana_1",
						"reason":{"type":"query_shard_exception","reason":"No mapping found for [@timestamp] in order to sort on"}},
					{"shard":1,"index":"wazuh-alerts-4.x-2026.11.09",
						"reason":{"type":"parse_exception","reason":"failed to parse date field [not-a-date]"}}
				]},
			"hits": {"total": {"value": 0, "relation": "eq"}, "hits": []}
		}`))
	})

	_, err := svc.Stats(statsQuery())
	if err == nil {
		t.Fatal("a failure on the alert index was reported as 0 alerts")
	}
	if !strings.Contains(err.Error(), "wazuh-alerts") {
		t.Errorf("error should name the failing index, got %q", err)
	}
}

// TestStatsToleratesUnrelatedIndexFailures is the regression test for the
// other direction. The configured search URL spans the whole cluster, so
// .kibana_1, .opendistro_security and wazuh-states-* fail the @timestamp sort
// on every query. Treating that as an error turned every quiet time range -
// a fresh deployment, a weekend, "last hour" on an idle org - into a 502.
func TestStatsToleratesUnrelatedIndexFailures(t *testing.T) {
	svc := newServiceAgainst(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{
			"took": 7,
			"timed_out": false,
			"_shards": {"total": 23, "successful": 3, "skipped": 0, "failed": 20,
				"failures": [
					{"shard":0,"index":".kibana_1",
						"reason":{"type":"query_shard_exception","reason":"No mapping found for [@timestamp] in order to sort on"}},
					{"shard":0,"index":".opendistro_security",
						"reason":{"type":"query_shard_exception","reason":"No mapping found for [@timestamp] in order to sort on"}},
					{"shard":0,"index":"wazuh-states-inventory-ports-mac.home",
						"reason":{"type":"query_shard_exception","reason":"No mapping found for [@timestamp] in order to sort on"}}
				]},
			"hits": {"total": {"value": 0, "relation": "eq"}, "hits": []},
			"aggregations": {
				"by_tactic": {"buckets": []},
				"by_agent": {"buckets": []},
				"trend": {"buckets": []},
				"critical": {"doc_count": 0}
			}
		}`))
	})

	stats, err := svc.Stats(statsQuery())
	if err != nil {
		t.Fatalf("a genuinely empty range was reported as a failure: %v", err)
	}
	if stats.Total != 0 {
		t.Errorf("want total=0 for an empty range, got %d", stats.Total)
	}
}

// TestStatsSucceedsOnHealthyResponse keeps the fix honest: a good answer must
// still decode into the aggregation the dashboard renders.
func TestStatsSucceedsOnHealthyResponse(t *testing.T) {
	svc := newServiceAgainst(t, func(w http.ResponseWriter, r *http.Request) {
		if u, p, ok := r.BasicAuth(); !ok || u != "admin" || p != "secret" {
			t.Errorf("stats query did not carry the indexer credentials (ok=%v user=%q)", ok, u)
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{
			"took": 5,
			"timed_out": false,
			"_shards": {"total": 3, "successful": 3, "skipped": 0, "failed": 0},
			"hits": {"total": {"value": 6, "relation": "eq"}, "hits": []},
			"aggregations": {
				"by_tactic": {"buckets": [{"key": "Credential Access", "doc_count": 6}]},
				"by_agent": {"buckets": [{"key": "probe", "doc_count": 6}]},
				"trend": {"buckets": [{"key_as_string": "2026-11-09T13:00:00.000Z", "doc_count": 6,
					"severity": {"buckets": [{"key": "medium", "doc_count": 6}]}}]},
				"critical": {"doc_count": 1}
			}
		}`))
	})

	stats, err := svc.Stats(statsQuery())
	if err != nil {
		t.Fatalf("healthy response rejected: %v", err)
	}
	if stats.Total != 6 || stats.Critical != 1 {
		t.Errorf("want total=6 critical=1, got total=%d critical=%d", stats.Total, stats.Critical)
	}
	if len(stats.ByTactic) != 1 || stats.ByTactic[0].Key != "Credential Access" {
		t.Errorf("tactic buckets not decoded: %+v", stats.ByTactic)
	}
	if len(stats.Trend) != 1 || stats.Trend[0].Medium != 6 {
		t.Errorf("trend buckets not decoded: %+v", stats.Trend)
	}
}

// TestStatsFailsWhenIndexerIsUnreachable covers the transport error path.
func TestStatsFailsWhenIndexerIsUnreachable(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) {}))
	url := srv.URL
	srv.Close() // nothing is listening any more

	cfg := conf.Configuration{}
	cfg.WAZUH.URL = url + "/_search/"
	logger := logging.NewEULogger("opensearch-test", "logs/opensearch_test.log")
	svc := opensearchservice.NewOpenSearhcService(nil, nil, nil,
		&http.Client{Timeout: 2 * time.Second}, cfg, logger)

	if _, err := svc.Stats(statsQuery()); err == nil {
		t.Fatal("an unreachable indexer was reported as success")
	}
}
