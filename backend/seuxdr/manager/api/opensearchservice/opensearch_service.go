package opensearchservice

import (
	conf "SEUXDR/manager/config"
	"SEUXDR/manager/db"
	"SEUXDR/manager/db/scopes"
	"SEUXDR/manager/helpers"
	"SEUXDR/manager/logging"
	"bytes"
	"crypto/tls"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/sirupsen/logrus"
	"gorm.io/gorm"
)

type OpenSearchService interface {
	Search(qry helpers.LogQuery) (helpers.OpenSearchData, error)
	Stats(qry helpers.LogQuery) (helpers.AlertStats, error)
	SearchWithoutOrgFilter(timestampRange helpers.TimestampRange) (helpers.OpenSearchData, error)
	getByQuery(qry helpers.LogQuery) error
	getAgentMap(orgID, groupID int64) ([]helpers.AgentDetails, error)
}

type openSearchService struct {
	orgRepo   db.OrganisationsRepository
	groupRepo db.GroupRepository
	agentRepo db.AgentRepository
	RawAlerts helpers.Response
	Alerts    helpers.OpenSearchData
	client    *http.Client
	config    conf.Configuration
	logger    logging.EULogger
}

func NewOpenSearchServiceFactory(dbConn *gorm.DB, logger logging.EULogger) OpenSearchService {
	// Create custom HTTP client (disable SSL verification)
	client := &http.Client{
		Timeout: 10 * time.Second, // Set request timeout
		Transport: &http.Transport{
			TLSClientConfig: &tls.Config{InsecureSkipVerify: true}, // Ignore SSL certificate errors
		},
	}
	orgRepo := db.NewOrganisationsRepository(dbConn)
	groupRepo := db.NewGroupRepository(dbConn)
	agentRepo := db.NewAgentRepository(dbConn)

	cfg := conf.GetConfigFunc()()

	return NewOpenSearhcService(orgRepo, groupRepo, agentRepo, client, cfg, logger)

}

func NewOpenSearhcService(orgRepo db.OrganisationsRepository, groupRepo db.GroupRepository, agentRepo db.AgentRepository, client *http.Client, config conf.Configuration, logger logging.EULogger) OpenSearchService {
	return &openSearchService{orgRepo: orgRepo, groupRepo: groupRepo, agentRepo: agentRepo, client: client, config: config, logger: logger}
}

// maxAlertHits caps the search_after paging loop. Without a ceiling a single
// /view/alerts call with no size pages through every matching document, which
// on a busy deployment is the whole index in one response body.
const maxAlertHits = 50000

// maxResponseBytes caps how much of an indexer response is read. A hostile or
// broken indexer must not be able to make the manager allocate without bound.
const maxResponseBytes = 256 << 20

// doSearch sends one query to the indexer and decodes the response.
//
// Everything here used to be best-effort: the HTTP status was ignored, and a
// non-JSON body or a shard failure was turned into "no hits". That is how a
// deployment can run for months with a registered agent that delivers alerts
// and a dashboard that shows zero - an indexer that answers 401, or answers
// 200 with every shard of wazuh-alerts-* failing, is indistinguishable from an
// empty index unless the status and _shards are checked.
func (searchSvc *openSearchService) doSearch(url string, query interface{}) (helpers.Response, []byte, error) {
	var result helpers.Response

	jsonData, err := json.Marshal(query)
	if err != nil {
		return result, nil, fmt.Errorf("failed to build search query: %w", err)
	}

	req, err := http.NewRequest("POST", url, bytes.NewBuffer(jsonData))
	if err != nil {
		return result, nil, fmt.Errorf("failed to create search request: %w", err)
	}
	req.Header.Set("Content-Type", "application/json")
	req.SetBasicAuth(searchSvc.config.WAZUH.USERNAME, searchSvc.config.WAZUH.PASSWORD)

	resp, err := searchSvc.client.Do(req)
	if err != nil {
		searchSvc.logger.LogWithContext(logrus.ErrorLevel, "alert search transport error", logrus.Fields{"error": err.Error()})
		return result, nil, fmt.Errorf("failed to reach the alert index: %w", err)
	}
	defer resp.Body.Close()

	body, err := io.ReadAll(io.LimitReader(resp.Body, maxResponseBytes))
	if err != nil {
		return result, nil, fmt.Errorf("failed to read the alert index response: %w", err)
	}

	// A 401 from the indexer (missing or stale INDEXER_USERNAME/PASSWORD) is the
	// single most common reason a dashboard shows no alerts. Say so.
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		searchSvc.logger.LogWithContext(logrus.ErrorLevel, "alert index rejected the search", logrus.Fields{
			"status": resp.StatusCode,
			"body":   truncateForLog(body),
		})
		return result, body, fmt.Errorf("alert index returned status %d", resp.StatusCode)
	}

	if err := json.Unmarshal(body, &result); err != nil {
		searchSvc.logger.LogWithContext(logrus.ErrorLevel, "alert index returned an undecodable response", logrus.Fields{
			"status": resp.StatusCode,
			"error":  err.Error(),
			"body":   truncateForLog(body),
		})
		return result, body, errors.New("alert index returned an unreadable response")
	}

	// OpenSearch answers 200 with _shards.failed > 0 when a query fails on some
	// or all shards (a bad timestamp range, a closed index, an unassigned
	// shard). Those documents are simply absent from hits.
	//
	// What matters is WHICH index failed, not how many shards did. The
	// configured search URL spans the whole cluster, and the indices that are
	// not alert indices have no @timestamp mapping, so they fail the sort
	// clause on literally every query - counting those as a failure would turn
	// every quiet time range into an error.
	if result.Shards.Failed > 0 {
		alertIndexFailed, firstReason := alertIndexFailure(result.Shards.Failures)

		if alertIndexFailed || result.Shards.Successful == 0 {
			searchSvc.logger.LogWithContext(logrus.ErrorLevel, "alert search failed on the alert index - results are incomplete", logrus.Fields{
				"shards_failed":     result.Shards.Failed,
				"shards_successful": result.Shards.Successful,
				"shards_total":      result.Shards.Total,
				"hits":              len(result.Hits.Hits),
				"reason":            firstReason,
				"body":              truncateForLog(body),
			})
			return result, body, fmt.Errorf("alert search failed on %d of %d shards: %s", result.Shards.Failed, result.Shards.Total, firstReason)
		}

		// Benign: indices that carry no alerts could not satisfy the sort. Say
		// so once, at warn level and without the body - this path is hit by
		// every single query, including the active-response poll every 30s.
		searchSvc.logger.LogWithContext(logrus.WarnLevel, "alert search skipped indices with no alert mapping", logrus.Fields{
			"shards_failed":     result.Shards.Failed,
			"shards_successful": result.Shards.Successful,
			"hits":              len(result.Hits.Hits),
			"hint":              "point wazuh.url at " + alertIndexPrefix + "*/_search to stop searching unrelated indices",
		})
	}

	if result.TimedOut {
		searchSvc.logger.LogWithContext(logrus.WarnLevel, "alert search timed out in the index - results are incomplete", logrus.Fields{
			"hits": len(result.Hits.Hits),
		})
	}

	return result, body, nil
}

// alertIndexPrefix is the index family that actually holds alerts. Wazuh
// writes them to wazuh-alerts-<major>.x-<date>; a failure on anything else is
// a failure to search an index that had no alerts to return in the first
// place.
const alertIndexPrefix = "wazuh-alerts"

// alertIndexFailure reports whether any shard of an alert index failed, and
// returns a short description of the first failure for the log and the error.
func alertIndexFailure(failures []helpers.ShardFailure) (bool, string) {
	var firstReason string
	alertIndexFailed := false

	for _, f := range failures {
		reason := fmt.Sprintf("%s on %s: %s", f.Reason.Type, f.Index, f.Reason.Reason)
		if strings.HasPrefix(f.Index, alertIndexPrefix) {
			// An alert-index failure is the one that matters, so it wins the
			// slot even if a benign failure was reported first.
			return true, reason
		}
		if firstReason == "" {
			firstReason = reason
		}
	}

	// A cluster that reports failures without naming them leaves nothing to
	// discriminate on; the Successful == 0 check in the caller still applies.
	if firstReason == "" {
		firstReason = "no failure detail reported"
	}
	return alertIndexFailed, firstReason
}

// truncateForLog keeps an indexer error body short enough to log.
func truncateForLog(body []byte) string {
	const limit = 512
	if len(body) > limit {
		return string(body[:limit]) + "..."
	}
	return string(body)
}

func (searchSvc *openSearchService) Search(qry helpers.LogQuery) (helpers.OpenSearchData, error) {
	var (
		agentMap []helpers.AgentDetails
		err      error
	)

	orgID, err := strconv.Atoi(qry.Query.OrgID)
	if err != nil {
		return searchSvc.Alerts, err
	}

	groupID, err := strconv.Atoi(qry.Query.GroupID)
	if err != nil {
		groupID = 0
	}

	org, err := searchSvc.orgRepo.Get(scopes.ByID(int64(orgID)))
	if err != nil {
		return searchSvc.Alerts, err
	}

	if org.IsEmpty() {
		return searchSvc.Alerts, fmt.Errorf("invalid org id %s", qry.Query.OrgID)
	}

	if err = searchSvc.getByQuery(qry); err != nil {
		return searchSvc.Alerts, err
	}

	if agentMap, err = searchSvc.getAgentMap(org.ID, int64(groupID)); err != nil {
		return searchSvc.Alerts, err
	}

	searchSvc.Alerts.AgentMap = agentMap
	searchSvc.Alerts.Response = searchSvc.RawAlerts.Hits.Hits

	return searchSvc.Alerts, nil

}

// SearchWithoutOrgFilter searches for alerts without filtering by organization or group
// This is used by active response service to process alerts across all tenants
func (searchSvc *openSearchService) SearchWithoutOrgFilter(timestampRange helpers.TimestampRange) (helpers.OpenSearchData, error) {
	var alerts helpers.OpenSearchData

	// Build query without org/group filters - include both logs and alerts
	query := map[string]interface{}{
		"query": map[string]interface{}{
			"bool": map[string]interface{}{
				"should": []map[string]interface{}{
					{
						"term": map[string]interface{}{
							"input.type": "log",
						},
					},
					{
						"term": map[string]interface{}{
							"input.type": "alert",
						},
					},
					{
						"exists": map[string]interface{}{
							"field": "rule.level", // Wazuh alerts always have rule.level
						},
					},
				},
				"minimum_should_match": 1,
				"filter": []map[string]interface{}{
					{
						"range": map[string]interface{}{
							"timestamp": map[string]interface{}{
								"gte":    timestampRange.GTE,
								"lte":    timestampRange.LTE,
								"format": "strict_date_optional_time",
							},
						},
					},
				},
			},
		},
		// _doc breaks ties: sorting on @timestamp alone makes search_after
		// re-read every row sharing a timestamp, which is why this endpoint
		// returned duplicates and the dashboard had to de-duplicate by _id.
		"sort": []map[string]interface{}{
			{
				"@timestamp": map[string]string{
					"order": "desc",
				},
			},
			{
				"_doc": map[string]string{
					"order": "asc",
				},
			},
		},
	}

	// Execute query and collect all results
	var allHits []helpers.Alert
	var lastSort []interface{} // Stores last sort values

	for {
		// Set search_after if it's not the first request
		if len(lastSort) > 0 {
			query["search_after"] = lastSort
		}

		// Execute the query
		hits, err := searchSvc.fetchNextBatch(query)
		if err != nil {
			// A failing page used to end the loop silently and the caller got
			// however much had been collected, with no indication that the
			// rest was missing.
			if len(allHits) == 0 {
				return alerts, err
			}
			searchSvc.logger.LogWithContext(logrus.ErrorLevel, "stopped paging alerts after an index error - results are incomplete", logrus.Fields{
				"error": err.Error(),
				"hits":  len(allHits),
			})
			break
		}

		// Process results
		if len(hits) == 0 {
			break // No more data
		}

		// Update last sort values
		lastSort = hits[len(hits)-1].Sort
		if len(lastSort) == 0 {
			break // nothing to page from, and repeating the query would loop
		}

		allHits = append(allHits, hits...)

		if len(allHits) >= maxAlertHits {
			searchSvc.logger.LogWithContext(logrus.WarnLevel, "alert result set truncated at the hard cap", logrus.Fields{
				"cap": maxAlertHits,
			})
			break
		}
	}

	// Set response without agent mapping (not needed for active response)
	alerts.Response = allHits
	// AgentMap is left empty since active response doesn't need agent details

	return alerts, nil
}

func (searchSvc *openSearchService) getByQuery(qry helpers.LogQuery) error {
	// OpenSearch/Elasticsearch URL

	url := searchSvc.config.WAZUH.URL

	orgMatch := fmt.Sprintf("org_id=%s", qry.Query.OrgID)

	// JSON payload (match all documents)
	// Define the query payload with sorting and timestamp range filter
	// Construct the base must clause
	// Wazuh alert documents don't have input.type; filter only by full_log content and timestamp
	mustClauses := []map[string]interface{}{
		{
			"match_phrase": map[string]interface{}{
				"full_log": orgMatch,
			},
		},
	}

	// If group_id is present, add it to the must clause
	if len(qry.Query.GroupID) > 0 {
		mustClauses = append(mustClauses, map[string]interface{}{
			"match_phrase": map[string]interface{}{
				"full_log": fmt.Sprintf("group_id=%s", qry.Query.GroupID),
			},
		})
	}

	// Now build the full query
	query := map[string]interface{}{
		"query": map[string]interface{}{
			"bool": map[string]interface{}{
				"must": mustClauses,
				"filter": []map[string]interface{}{
					{
						"range": map[string]interface{}{
							"timestamp": map[string]interface{}{
								"gte":    qry.Query.GTE,
								"lte":    qry.Query.LTE,
								"format": "strict_date_optional_time",
							},
						},
					},
				},
			},
		},
		// _doc breaks ties: sorting on @timestamp alone makes search_after
		// re-read every row sharing a timestamp, which is why this endpoint
		// returned duplicates and the dashboard had to de-duplicate by _id.
		"sort": []map[string]interface{}{
			{
				"@timestamp": map[string]string{
					"order": "desc",
				},
			},
			{
				"_doc": map[string]string{
					"order": "asc",
				},
			},
		},
	}

	// A caller that asked for a bounded page gets exactly that - no paging loop.
	// The size has to go in the body, so drop the ?size=10000 the configured URL
	// carries - OpenSearch rejects a request that sets size in both places.
	if qry.Query.Size > 0 {
		query["size"] = qry.Query.Size
		url = searchSvc.searchBaseURL()
	}

	result, _, err := searchSvc.doSearch(url, query)
	if err != nil {
		return err
	}
	searchSvc.RawAlerts = result

	// Bounded request: the single response above is the whole answer.
	if qry.Query.Size > 0 {
		return nil
	}

	// Seed search_after from the page already fetched above. Without this the
	// loop's first iteration sent the identical request again and appended the
	// same hits a second time, so every document on page one came back twice -
	// the duplication the dashboard used to work around by de-duplicating on
	// _id. A short first page also means there is nothing left to page.
	hits := searchSvc.RawAlerts.Hits.Hits
	if len(hits) == 0 {
		return nil
	}
	lastSort := hits[len(hits)-1].Sort

	for {
		if len(lastSort) == 0 {
			break // nothing to page from
		}
		if len(searchSvc.RawAlerts.Hits.Hits) >= maxAlertHits {
			searchSvc.logger.LogWithContext(logrus.WarnLevel, "alert result set truncated at the hard cap", logrus.Fields{
				"cap":      maxAlertHits,
				"org_id":   qry.Query.OrgID,
				"group_id": qry.Query.GroupID,
			})
			break
		}
		query["search_after"] = lastSort

		hits, err := searchSvc.fetchNextBatch(query)
		if err != nil {
			// Returning the pages collected so far without saying anything is
			// how a partial answer passed for a complete one.
			searchSvc.logger.LogWithContext(logrus.ErrorLevel, "stopped paging alerts after an index error - results are incomplete", logrus.Fields{
				"error": err.Error(),
				"hits":  len(searchSvc.RawAlerts.Hits.Hits),
			})
			break
		}
		if len(hits) == 0 {
			break // No more data
		}

		lastSort = hits[len(hits)-1].Sort
		searchSvc.RawAlerts.Hits.Hits = append(searchSvc.RawAlerts.Hits.Hits, hits...)
	}

	return nil
}

// fetchNextBatch fetches one search_after page.
func (searchSvc *openSearchService) fetchNextBatch(query interface{}) ([]helpers.Alert, error) {
	result, _, err := searchSvc.doSearch(searchSvc.config.WAZUH.URL, query)
	if err != nil {
		return nil, err
	}
	return result.Hits.Hits, nil
}

func (searchSvc *openSearchService) getAgentMap(orgID int64, groupID int64) ([]helpers.AgentDetails, error) {

	// Create a map with the struct as the key
	data := []helpers.AgentDetails{}

	if orgID <= 0 {
		return data, errors.New("invalid org id")
	}
	org, err := searchSvc.orgRepo.Get(scopes.ByID(orgID))
	if err != nil {
		return data, err
	}

	groups, err := searchSvc.groupRepo.Find(scopes.ByOrgID(org.ID))
	if err != nil {
		return data, err
	}

	agentScopes := []func(*gorm.DB) *gorm.DB{}
	if groupID > 0 {
		agentScopes = append(agentScopes, scopes.ByGroupID(groupID))
	} else {
		var groupIDs []int64
		for _, group := range groups {
			groupIDs = append(groupIDs, group.ID)
		}
		agentScopes = append(agentScopes, scopes.ByGroupIDs(groupIDs))
	}

	agents, err := searchSvc.agentRepo.Find([]string{"Group"}, agentScopes...)
	if err != nil {
		return data, err
	}

	// prepare a map for finding the agent OS in O(1)
	for _, agent := range agents {
		// group_id is a nullable column: an agent row without a group used to
		// panic here on the nil dereference.
		if agent.GroupID == nil {
			searchSvc.logger.LogWithContext(logrus.WarnLevel, "skipping agent with no group in the alert agent map", logrus.Fields{
				"agent_uuid": agent.AgentID,
			})
			continue
		}
		cleanedName := strings.TrimSuffix(agent.Name, ".local")
		data = append(data, helpers.AgentDetails{HostName: strings.TrimSpace(cleanedName), GroupID: *agent.GroupID, OS: agent.OS, GroupName: agent.Group.Name})
	}

	return data, nil
}

// searchBaseURL is the configured search endpoint without its query string.
// The configured value carries "?size=10000" for the unbounded alert listing;
// callers that set size in the body (a bounded page, or size 0 for an
// aggregation) must not also send it in the URL.
func (searchSvc *openSearchService) searchBaseURL() string {
	u := searchSvc.config.WAZUH.URL
	if i := strings.Index(u, "?"); i >= 0 {
		u = u[:i]
	}
	return strings.TrimSuffix(u, "/")
}

// Stats answers the dashboard's questions - how many alerts, how many critical,
// the split by MITRE tactic and by agent, and the hourly trend - with a single
// aggregation query.
//
// The dashboards used to fetch every alert in the range and count them in the
// browser. On a live deployment that is tens of thousands of documents and tens
// of megabytes per page load, to render six numbers and two charts. OpenSearch
// does the counting here and returns a few kilobytes.
func (searchSvc *openSearchService) Stats(qry helpers.LogQuery) (helpers.AlertStats, error) {
	var stats helpers.AlertStats

	orgMatch := fmt.Sprintf("org_id=%s", qry.Query.OrgID)
	mustClauses := []map[string]interface{}{
		{"match_phrase": map[string]interface{}{"full_log": orgMatch}},
	}
	if len(qry.Query.GroupID) > 0 {
		mustClauses = append(mustClauses, map[string]interface{}{
			"match_phrase": map[string]interface{}{"full_log": fmt.Sprintf("group_id=%s", qry.Query.GroupID)},
		})
	}

	// Only a fixed set of bucket widths is accepted - the value goes straight
	// into the OpenSearch query and an unknown one just fails the request.
	interval := "1h"
	switch qry.Query.Interval {
	case "1h", "3h", "6h", "12h", "1d", "7d":
		interval = qry.Query.Interval
	}

	query := map[string]interface{}{
		// size 0: we want the counts, never the documents.
		"size": 0,
		// Without this hits.total caps at 10000 and the dashboard shows 10000
		// alerts no matter how many there really are.
		"track_total_hits": true,
		"query": map[string]interface{}{
			"bool": map[string]interface{}{
				"must": mustClauses,
				"filter": []map[string]interface{}{
					{"range": map[string]interface{}{
						"timestamp": map[string]interface{}{
							"gte":    qry.Query.GTE,
							"lte":    qry.Query.LTE,
							"format": "strict_date_optional_time",
						},
					}},
				},
			},
		},
		"aggs": map[string]interface{}{
			"by_tactic": map[string]interface{}{
				"terms": map[string]interface{}{"field": "rule.mitre.tactic", "size": 20},
			},
			"by_agent": map[string]interface{}{
				"terms": map[string]interface{}{"field": "agent.name", "size": 10},
			},
			"trend": map[string]interface{}{
				"date_histogram": map[string]interface{}{
					"field":          "timestamp",
					"fixed_interval": interval,
					"min_doc_count":  0,
				},
				// Severity bands per bucket - the trend chart plots one line each.
				"aggs": map[string]interface{}{
					"severity": map[string]interface{}{
						"range": map[string]interface{}{
							"field": "rule.level",
							"ranges": []map[string]interface{}{
								{"key": "low", "to": 4},
								{"key": "medium", "from": 4, "to": 8},
								{"key": "high", "from": 8, "to": 12},
								{"key": "critical", "from": 12},
							},
						},
					},
				},
			},
			// Wazuh rule levels >= 12 are what the dashboard calls critical.
			"critical": map[string]interface{}{
				"filter": map[string]interface{}{
					"range": map[string]interface{}{"rule.level": map[string]interface{}{"gte": 12}},
				},
			},
		},
	}

	// doSearch checks the status and _shards for us: a stats query that failed
	// in the index must not come back as "0 alerts, 0 critical".
	_, body, err := searchSvc.doSearch(searchSvc.searchBaseURL(), query)
	if err != nil {
		return stats, err
	}

	var parsed struct {
		Hits struct {
			Total struct {
				Value int `json:"value"`
			} `json:"total"`
		} `json:"hits"`
		Aggregations struct {
			ByTactic struct {
				Buckets []struct {
					Key      string `json:"key"`
					DocCount int    `json:"doc_count"`
				} `json:"buckets"`
			} `json:"by_tactic"`
			ByAgent struct {
				Buckets []struct {
					Key      string `json:"key"`
					DocCount int    `json:"doc_count"`
				} `json:"buckets"`
			} `json:"by_agent"`
			Trend struct {
				Buckets []struct {
					KeyAsString string `json:"key_as_string"`
					DocCount    int    `json:"doc_count"`
					Severity    struct {
						Buckets []struct {
							Key      string `json:"key"`
							DocCount int    `json:"doc_count"`
						} `json:"buckets"`
					} `json:"severity"`
				} `json:"buckets"`
			} `json:"trend"`
			Critical struct {
				DocCount int `json:"doc_count"`
			} `json:"critical"`
		} `json:"aggregations"`
	}
	if err := json.Unmarshal(body, &parsed); err != nil {
		return stats, fmt.Errorf("error parsing stats response: %v", err)
	}

	stats.Total = parsed.Hits.Total.Value
	stats.Critical = parsed.Aggregations.Critical.DocCount
	for _, b := range parsed.Aggregations.ByTactic.Buckets {
		stats.ByTactic = append(stats.ByTactic, helpers.AlertBucket{Key: b.Key, Count: b.DocCount})
	}
	for _, b := range parsed.Aggregations.ByAgent.Buckets {
		stats.ByAgent = append(stats.ByAgent, helpers.AlertBucket{Key: b.Key, Count: b.DocCount})
	}
	for _, b := range parsed.Aggregations.Trend.Buckets {
		bucket := helpers.TrendBucket{Key: b.KeyAsString, Count: b.DocCount}
		for _, sev := range b.Severity.Buckets {
			switch sev.Key {
			case "critical":
				bucket.Critical = sev.DocCount
			case "high":
				bucket.High = sev.DocCount
			case "medium":
				bucket.Medium = sev.DocCount
			case "low":
				bucket.Low = sev.DocCount
			}
		}
		stats.Trend = append(stats.Trend, bucket)
	}

	return stats, nil
}
