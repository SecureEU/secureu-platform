# /simplify — backend review (read-only)

Scope: the whole `backend/` tree (~62k tracked LOC), not the pending diff.
4 agents (reuse, simplification, efficiency, altitude), deduped.
**No edits made.** The "no code edits until I approve the map" hold is still on.

Tier A = I read the lines myself. Tier B = agent-reported, consistent, not personally line-read.

---

## Tier A — verified personally

### A1. Anomaly-detection dispatch is a guaranteed no-op, on a live Kafka path
`anomaly-detection/.../services/impl/AnomalyDetectionServiceImpl.java:42`

```java
private AnomalyDetectionComponentService getService(AdComponentEntity adc){
    return null;
}
```
- `AnomalyDetectionComponentService` has **0 implementers repo-wide** (grep returns only its own declaration + 4 references inside this one file).
- `addComponentService:36` therefore adds `null` to the set; `detect():48` iterates and skips it via `if (… != null)`.
- Live path: `ad/handlers/KafkaHandler.java:36` (`@KafkaListener`) → `NetworkHandler.java:21` → `detect()` → nothing.

**NOT the same thing as the ML pipeline.** The real anomaly detection is `AdmlScheduler`/`AdmlAlgorithm` (A3) and is unaffected. This is a second, stillborn dispatch sitting on the pcap Kafka topic.
Removable: the `Set` field, both add/remove methods, `getService`, the loop body, and the interface file — ~40 lines + 1 file.

### A2. The agent MD5-hashes every monitored log file and throws the result away
`seuxdr/agent/monitoring/filemonitor/metadata_linux_amd64.go:29-36` (same in `_arm64`, `_darwin`, `_windows`)

```go
hash := md5.New()
if _, err := io.Copy(hash, file); err != nil { … }   // reads the ENTIRE file
return FileMetadata{ …, Hash: md5.Sum(nil), … }      // stores the hash of EMPTY input
```
`hash` is never read. `md5.Sum(nil)` is a constant. `filemonitor.go:109` recomputes the same constant and overwrites the field. `.Hash` is only ever nil-checked (`agent/db/models/log_files.go:22`), never compared.
Cost: every byte of every monitored file (a multi-GB `/var/log/syslog` is normal) read and hashed per `monitorSysLogFile` call, for a constant.
Fix: delete the open/`io.Copy`/hash block, keep `os.Stat` inode+size+mtime.

### A3. The ML pipeline runs every 1 second; the intent was every 60
`anomaly-detection/.../kernel/AdmlScheduler.java:40-41`

```java
//@Scheduled(cron = "*/60 * * * * *") // la fiecare minut / 60 secunde
@Scheduled(fixedDelay = 1000)
```
Enabled by default (`application.properties:152`, `application-docker.properties:33`). Each cycle builds a full-table `newAPIHadoopRDD` over `adml_flows` with no time range, purges HBase, and trains two KMeans models. **60x the intended work.**

### A4. `logLogstashLineThrottled` cluster is dead
`dtm/manager/ToolProcessManager.java:518` — **0 callers.** Both `LogstashLineState` references (L520, L536) are inside that one dead method. Dead with it: the class (L707), the `logstashLineState` map (L59), `LOGSTASH_ERROR_NULL_PATTERN` (L514). ~55 lines.
Stranded when `drainStreamInBackground` (L491) started discarding every byte.

### A5. 67.2 MB of Suricata rules tracked twice
- `dtmad/monitoring/suricata/rules` — 53 files, **44,321,587 B**
- `dtmad/data-traffic-monitoring/src/main/resources/suricata/rules/other` — 58 files, **22,897,722 B**

Two vintages of the same ET Open tarball. `monitoring/setup.sh:13-23` already re-downloads the first one, so it is derivable state committed by accident. The second is `ADD`-ed into the image (`data-traffic-monitoring/Dockerfile:53`) and packaged into the jar.

### A6. 36 `.pyc` files tracked (241,956 B)
`backend/darkweb/__pycache__/`, `darkweb/app/utils/__pycache__/`, `sqs/app/__pycache__/` — three Python versions (3.8/3.10/3.13), including ghosts of modules that no longer exist (`controller`, `dynamic_keyword_search_v01`, `dark_web_engine_refactor`, `darkweb_engine`, `get_data_v01`, `scrap_engines_v01`).

### A7. 15 dead GORM scope builders
`manager/db/scopes/agent_version_scopes.go` (10 of 15 funcs) + `scopes.go` (5 of 18) — ~95 of 246 lines.
Spot-checked `ByPlatform`, `ByVersionAndPlatform`, `ByGroupVersionAndPlatform`: **1 ref each = the definition**. They form a 3-deep ladder where each wraps the previous and none is called.
**Distinct from** the already-known "16 manager repos x 5 methods".

### A8. `backend/seuxdr/` is ONE Go module — the agent↔manager duplication is directly fixable
`go.mod` → `module SEUXDR`, and `agent/` already imports `SEUXDR/manager/logging` in 4 places. So these are real:
- AES-GCM pair written 3x in production code — `agent/comms/utils.go:92` is character-identical to `manager/api/agentauthenticationservice/authentication_service.go:191`; `agent/storage/storage.go:35`+`:69` is a third. (A 4th, `manager/utils/dbutils.go:146 MockEncryptedPayload`, is a test helper — lower value.) **Already drifted:** the `storage.go:69` copy omits the `len(ciphertext) < nonceSize` guard the others have.
- `agent/encryptionservice/encryptionservice.go:44-88` re-implements `helpers.ConvertBytesToPrivateKey`/`ConvertBytesToPublicKey` (`manager/helpers/helpers.go:386`, `:400`).
- `agent/agentd/generation.go:37,71` duplicates `GenerateRSAKeyPair`/`SavePublicKeyToFile` (`manager/helpers/helpers.go:363`, `:339`); `agent/helpers/helpers.go:41 FileExists` duplicates `manager/helpers/helpers.go:27`. **Already drifted:** `savePrivateKeyToFile:50` writes PKCS1 where the manager writes PKCS8.

### A9. All `manager_front` findings are MOOT
Four agents raised items there (duplicate alert POST on mount, 120k needless RegExp allocs, `createUserForm`/`editUserForm` 92 shared lines, dead `constants.ts`, `faker.color.rgb()` re-randomising chart colours per render). Per CODEMAP §10 that SPA is **not built or served anywhere** — no compose file references it, on either host. Ignore unless the app gets wired up.

---

## Tier B — agent-reported, consistent, NOT personally line-read

**Efficiency**
- `dtm/services/impl/AssetCatalogueServiceImpl.java:294` — `findAll()` + linear scan **per captured packet** (via `EventServiceImpl:64` ← `KafkaHandler:97`). At 1k pps that's 1k full-table reads/sec. A cached list already exists at `:49`.
- `dtm/services/impl/AlertServiceImpl.java:43-54` — in-memory alert list cleared only by a manual `GET /alert/clearAll`; dedup linear-scans 7 string fields per entry → O(n²), heap grows for process lifetime; `getAlerts():229` re-sorts the whole list per read.
- `ad/kernel/prepare/AdmlPrepare.java:90,126,172,240` — one `Table.delete()` RPC per row across 4 scanner loops; the "parallel" `IntStream.range` is never `.parallel()`. Scan windows span 25 days.
- `agent/monitoring/syslogfile.go:235,244` + `loglisten.go:233` — 3 separate autocommit SQLite txns per log line (insert, full-row `Save` of the offset, delete). Journal mode is the default DELETE.
- `agent/monitoring/loglisten.go:126` — reconnect loads the entire pending-log backlog with no `LIMIT`.
- `agent/monitoring/loglisten.go:279-305` — `ListenWSAR` busy-spins a core when the socket is marked down without a read error (no blocking read, no sleep on the false branch).
- `darkweb/app/utils/engines.py:26` — live Tor `check_status` against every selected engine, 15 s timeout, on **every** `/search` request.
- `sqs/app/routers/dashboard.py:48-50,109-111` — 3 sequential blocking searches where one `msearch` would do.
- `dtm/handlers/KafkaHandler.java:59,71,87` — a new `ObjectMapper` per consumed message; `:74-75` parses the same string twice.
- `dtm/schedule/AssetCatalogueTouchScheduler.java:53` — N+1 `findById`+`save` per minute; config map rebuilt per asset inside the loop.
- `dtm/services/impl/AlertServiceImpl.java:68-78` — `COUNT(*)` + delete every 20 s to enforce 180-day retention (4320/day for something that can fire once a day).

**Reuse**
- AD vs DTM `KafkaConsumerConfig`/`KafkaProducerConfig` — ~290 lines maintained twice, already drifted on the JKS `@Value`. Both poms already depend on `sphinx-common`.
- `RestCallErrorHandler` / `SmConfig` / `SpringFoxConfig` duplicated AD↔DTM, ~160 lines.
- `getResponseModel(Boolean)` copy-pasted into **13 controllers**; the two `ResponseModel` classes have drifted (`message` vs `error`).
- 5 agent GORM repos, identical 5-method shell, ~238 lines; naming already drifted (`Find` vs `List`), and `pending_logs_repository.go:35`/`:49` are byte-identical bodies.
- `darkweb/app/utils/scrap_engines.py` — ~400 of 738 lines are one repeated scraper skeleton (17 `Session()` blocks, 21 `save_results`).
- `sqs` — 11 handlers hand-rolling the same time-window + hits/aggs unwrap (~90-150 lines).
- `sslchecker` — `is_port_open` pasted into 3 service modules; `services/__init__.py` is empty and is the obvious home.
- `redflags` — `find_latest_log_file` duplicated detector↔api; two psycopg2 layers over the same table with independent credential sources.

**Simplification**
- `ad` statistics chain is a shell: 74-line impl with L9-73 commented out, an **empty** interface, a `@RestController` with **no handler methods**, injected into `NetworkHandler` and never read (~105 lines, 3 files).
- 9 dead Java files, 289 lines (`AdmlMain`, `CountNumber`, `DnsKmeansMain`, `FileExportDPIMain`, `MergeDataSetMain`, `AdmlGeograph`, `AdmlStringUtils`, `ConsoleDPIExporter`, `GrafanaQueryTimeSeriesItem`) — `main()` harnesses shipped under `src/main`, i.e. in the production jar.
- ~190 lines of commented-out Java (`HttpFlowBuilder` 28% of the file, `DnsFlowBuilder` 29%, `ToolProcessManager:591-620`, `AdmlKMeans:132-157`).
- 6 unreferenced private Java methods (~50 lines), incl. `ToolController.avoidStatus()` which differs from `invalidStatus()` on the line above only in a string literal.
- 5 dead exported Go funcs in the agent (`SetWebSocketURL`, `ConnectionExists`, `CloseWSConnection`, `MapKeysAsStrings`, `ParseMicrosecondsToTime`, ~60 lines).
- `agent/monitoring/loglisten.go:92-110,152-172,180-205,215-238` — the same send→reconnect→ack block written 4x, ~110 lines → ~30.
- 6 dead CLI leftovers from the OnionSearch fork in `darkweb` (~90 lines); `count_results` has rotted (unpacks a 3-tuple where the live code uses dicts — it would raise if called).
- ~28 one-implementation Spring interfaces across both dtmad modules.

**Altitude**
- `[group_id=N] [org_id=N]` is appended as text by the agent at 4 sites, regexed back by the manager at 3, and queried by `match_phrase` on free text at 2 (`opensearch_service.go:220`, `:463`) — **9 live sites across 2 languages** (11/3 if `manager_front` counted, but see A9). Any line the regex misses is silently dropped. Deeper fix: carry `GroupID`/`OrgID` as struct fields and index them as OpenSearch fields, then filter with `term:`.
- `DTMApplication.java:138` — a `isWindows && TSHARK && path.startsWith("/")` special case hardcoding `C:/tools/Wireshark` inside the generic property loader. Deeper fix: a Windows Spring profile.
- `SimulationServiceImpl.java:158` — busy-polls `RDD.count()` with a hardcoded `-10` "margin of error" as a stand-in for "ingest finished"; never terminates if >10 rows are lost, no timeout.
- `UtilController.java:51` — a `@RestController` autowiring `AdminClient`/`KafkaConsumer` and running broker logic inline, with the topic allowlist written twice (`:73`, `:116`).
- `AlertServiceImpl.java:124` — 4-arm `instanceof` chain flattens structured subtype fields into a `details` prose string (`"Bytes: X, Packets: Y, FlowId: Z"`) — the same parse-it-back-later trap as the `group_id` one.
- `EventModel.java:62` — `SphinxLocalDateTimeDeserializer2` splits on `"\\."` to discard fractional seconds **and the timezone**, while `timestamp` on the same model uses a strict parser; the two fields are not comparable.
- `agent/main.go:255` — Windows updater shells to `wmic`, text-parses PIDs, `taskkill`s, then sleeps 10s + 5s + 5 escalating retries to get a handle released — while `replaceExecutable:378` already does the correct rename-then-`RunOnce` thing. ~20 s of unconditional latency per update.
- `darkweb` — the Tor SOCKS endpoint is a request parameter in theory and a hardcoded literal in 4 places in practice; `validate_engines` calls `sys.exit(1)` on the FastAPI request path and takes a fake argparse `Args` shim.
- `ProcessLifecycle` destroy/waitFor/destroyForcibly block duplicated verbatim in 4 classes.

---

## What I did NOT do

No edits, no deletions, no commits. Per `CLAUDE.md` ("Don't delete without asking") every item above is a proposal.
