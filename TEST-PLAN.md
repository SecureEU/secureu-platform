# SECUR-EU — what still needs testing

> **STATUS 2026-11-09.** Most of this is now fixed. `./run-tests.sh` runs every
> suite and prints what passed, what was skipped and why: currently **10 suites
> pass**, with `anomaly-detection` and the full frontend e2e skipped because they
> need live infrastructure. 385 tests exist where the repo previously had 38
> Playwright specs and no Python tests at all.
>
> Fixed and committed: §1/§7d (overview arithmetic), §7a (SSL false-safe),
> §7b (VSP fabricated 9.8), §7c (DTMAD device deletion), §9a (container reaper),
> §9b (Red Flags fields), §9c (AD 12-hour timestamps, dtm-package field count,
> DTM alert routing), §9d (dead config), plus SQS totals and the `.length` cards.
>
> **Still open:** §6 install/lifecycle (in progress), §8 the auth decision
> (yours), §2's remaining services, and the items listed under "Still outstanding"
> at the end.
>
> Section numbering below is unchanged so the commits stay traceable to it.

Status: research in progress. Branch `simplify-backend`, 143 files uncommitted.
Every claim below marked **[PROVEN]** was verified by reading the named file:line
in this session. **[OPEN]** means reported but not yet investigated.

## Where we are

Six crash-test agents have now exercised each backend service *in isolation*:
redflags+sqs, darkweb, sslchecker+vsp, seuxdr, dtmad, pentest. Roughly 4,000 live
requests, ~1,800 generated cases, all four pentest scan types run end to end
against metasploitable and juice-shop.

That leaves four areas **nothing has tested yet**, listed below in priority order.

---

## 1. The dashboard numbers are provably wrong (highest priority)

The standing question — "are the numbers in all the tools correct?" — has a
concrete answer for the pentest overview: **no**, in three independent ways.

### 1a. "Total Hosts" counts scans, not hosts — [PROVEN]

`parser/overviewResults.go:86` — `totalHosts := len(results)`.

`results` is the scan collection. So:

| What you did | What the dashboard says |
|---|---|
| scanned a /24 with 50 live hosts | `total_hosts: 1` |
| ran 10 web scans against one host | `total_hosts: 10` |

`countHosts` (`:70`) then splits those same scan documents into up/down by whether
the document has any data, so **"down hosts" is really "scans that produced no
results"** — which includes every failed and still-running scan.

### 1b. Every multi-host scan contributes zero ports — [PROVEN]

`getNestedValue` (`:116`) casts each level to `bson.M` and bails the moment it
meets an array. All three port/service/severity walkers ask for
`ndata.nmap.host.ports.port` (`:96`, `:219`, `:327`), and nmap emits `host` as an
**array** whenever more than one host answers. So for any CIDR or multi-host
scan: 0 open ports, 0 services, 0 severity bars — silently, with the detail page
showing the ports correctly.

This is why the detail view and the overview disagree.

### 1c. nmap/vulners CVEs are never counted as vulnerabilities — [PROVEN]

`TotalVulnerabilities` (`:156`) only sums `zdata.site[].alerts`, i.e. ZAP web
alerts. The vulners CVEs from the nmap stage are not counted at all. Measured on
metasploitable: **947 CVEs found, 62 reported.** A network-only scan always
reports 0 vulnerabilities however much it found.

**Test:** golden-file tests over `parser/` with recorded nmap XML for (a) one
host, (b) a /24 with several hosts, (c) network-only, (d) web-only, (e) multi.
Assert each overview field against hand-counted truth. No containers needed —
this is pure parsing, so it is fast and belongs in CI.

**Decision needed before fixing:** correcting these changes every number on the
dashboard, including in the two delivered pilots. That is a product call, not
mine.

---

## 2. No Python regression tests exist at all — [PROVEN]

`find backend -name 'test_*.py'` outside the vendored venv returns **nothing**.
No `conftest.py`, no `pytest.ini`, anywhere.

Five services are Python — `darkweb`, `redflags`, `sqs`, `sslchecker`, `vsp` —
and the agents fixed real defects in all of them (VSP scoring `null` as CVSS 9.8
CRITICAL; the dark web tool permanently reporting "all engines down"; a fork bomb;
an SSRF; cross-request state leakage). **Not one of those fixes is protected by a
test.** They were verified live and the evidence is gone.

**Test:** pytest per service, starting with the cases the agents already proved
break — boundary validation on every scorer input, the engine-timeout path, and
the request-isolation check. This is the single highest-value thing to write,
because it is the difference between "fixed" and "fixed until someone edits it".

---

## 3. The pentest API has no authentication — [PROVEN]

`server/server.go:30-45` installs `Recover`, `BodyLimit("1M")` and permissive
CORS. **No auth middleware of any kind.** All 19 routes are open, including
`DELETE /scans/:id` (`:64`), `DELETE /metasploit/:id` (`:135`) and
`DELETE /vsp/predictions` (`:148`, deletes all).

This bears directly on the delete buttons we disabled: that was **frontend-only
by your explicit decision**, and the backend routes behind those greyed-out
buttons are reachable by anyone who can address the port. Stating the fact, not
re-arguing the decision — but it is the reason the earlier deletions could not be
attributed to a user.

Also unauthenticated: `POST /nmap/start`, `/zap/start`, `/multi/start`,
`/metasploit/start` all take an arbitrary target. An open scan-launcher.

---

## 4. DTM ships Windows paths on a Linux host — [PROVEN]

`data-traffic-monitoring/src/main/resources/application.properties`:

```
:11  dtm.tool.tshark.logDir  = C:/tools/tshark
:35  dtm.tool.suricata.log   = C:/tools/Suricata/log
:45  dtm.tool.logstash.path  = C:/tools/logstash-9.2.0
```

This is why a literal directory named `backend/C:/` exists in the working tree,
containing `logs/dtm*.log`. Untracked, so it has never been committed — but the
properties are tracked and are what ships. Blast radius (which DTM features are
inert because of it) is being assessed.

---

## 5. Frontend has almost no coverage — [PROVEN]

43 pages, 75 components, 15 API route handlers. Playwright covers
redflags, seuxdr and setup/settings: **38 tests**. Nothing covers pentest
scans/exploitation, darkweb, sslchecker, VSP, SQS, the DTM/AD dashboards, or the
auth flow.

---

---

## 6. Install / restart / shutdown — audited, and it is the worst area

Agent findings, with the four highest-impact claims re-verified by me directly.

### 6a. Every backend restart destroys the DTM/AD database — [PROVEN, verified myself]

`backend/start.sh:58-64` starts `sphinx-postgres` with **no `-v`**, so
`postgres:15-alpine`'s declared `VOLUME` gets a fresh *anonymous* volume each run.
`backend/stop.sh:36-37` then does `docker stop` **and `docker rm`**, which defeats
the `docker start sphinx-postgres ||` fallback that would otherwise have reused
the container.

The comment directly above it, `stop.sh:33-34`, says *"their named volumes persist
their data across restart"*. **There are no named volumes for these three
containers.** The comment is wrong and is why nobody has noticed.

Effect: after `systemctl restart secureu-backend`, DTM re-runs Liquibase against
an empty schema — which looks like a clean, successful start — and every
user-configured DTM instance, port catalogue, process filter, AD threshold and
Grafana config is gone. Same for `kafka-dtm`/`zookeeper-dtm`: consumer offsets
reset every restart. Plus one orphaned PG volume leaked per cycle, forever;
`docker volume prune` appears nowhere in the repo.

**Test:** create a table, restart, assert it survives. One line, catches it
permanently.

### 6b. `stop.sh` cannot stop the pentest stack at all — [PROVEN, verified myself]

`pentest/docker_compose.yaml:15,29,43` use **mandatory** interpolation
(`${MONGO_PASSWORD:?...}`, `${MSF_DB_PASSWORD:?...}`). `stop.sh` never sources
`gen-secrets.sh`, and Compose resolves the project model for *every* subcommand
including `stop` — so it aborts before doing anything. `stop.sh:23` hides it with
`2>/dev/null`.

`systemctl stop secureu-backend` therefore **reports success while Mongo,
mongo-express and pentest-postgres stay up** (they are `restart: always`), leaving
27017 bound with live dashboard credentials.

The same fault makes `uninstall.sh:96-110` leave `mongo-data` behind, which
poisons the next install: `gen-secrets.sh` mints a new `MONGO_PASSWORD`, but
`MONGO_INITDB_ROOT_PASSWORD` is only honoured on an empty data dir, so **login
fails forever after a reinstall**.

### 6c. `backend/redflags/.env` is committed, with credentials — [PROVEN, verified myself]

Tracked in git. `.gitignore` covers `frontend/.env`, `backend/.secrets.env` and
`backend/pentest/.env` — but not this one.

```
POSTGRES_USER=user123
POSTGRES_PASSWORD=secureu_redflags_2026
POSTGRES_PORT=5433          # published as 0.0.0.0:5433, no bind address
```

Rotate the password, add the path to `.gitignore`, and remember the value stays in
git history.

### 6d. Unconditional passwordless root — [PROVEN, verified myself]

`install.sh:382` — `echo "$REAL_USER ALL=(ALL) NOPASSWD: ALL"`. The only thing
that needs it is `start.sh:5` running `./bin/server`; a single-command rule would
do.

### 6e. Other install-breakers — [PROVEN by agent, not independently re-checked]

- `start.sh` is `set -e` with **no error isolation on 10 of its steps**. Worst:
  line 283 runs the Wazuh installer, which curls `packages.wazuh.com`. No network
  to that host means step 10 never runs — DTM and AD never start — and under
  `Type=oneshot` the dying cgroup takes the backgrounded pentest server with it.
  Only Red Flags (line 209) has `|| true`.
- `deploy.yml` (the Ansible path) **cannot produce a working install**: no Maven
  step and no JAR build anywhere in it, so both Java apps `-jar` a path that does
  not exist; `TimeoutStartSec=600` against `install.sh`'s 10800 reintroduces the
  exact timeout `install.sh:416-419` documents; no `gen-secrets.sh` step, so
  `MONGODB_URI` can never agree with the generated password.
- `harden-firewall.sh` is **dead code** — `install.sh:378` only `chmod +x`s it,
  nothing ever runs it, and `ufw` is not in the package list. Kafka 9092,
  Zookeeper 2181 and both Logstash APIs are open on all interfaces.
- `startup.sh:97`'s duplicate-block guard uses an unquoted BRE where `/*` means
  "zero or more slashes" — the agent tested it: the guard **never matches**, so a
  duplicate Wazuh `<localfile>` stanza is appended on every container recreate.
- `startup.sh:59` reads `/root/wazuh-install-files.tar` but the file lands in the
  image `WORKDIR`, so the whole disk-watermark recovery loop is a 20-minute no-op
  — the "no alerts in UI" failure class.
- Zookeeper to Kafka is gated by a flat `sleep 3` (`start.sh:37`) while Postgres
  right below it gets a proper 30-iteration `pg_isready` loop. Works today only
  because `--restart unless-stopped` papers over the crash loop.
- **Zero resource limits platform-wide** — no `mem_limit`, `cpus`, `deploy:` or
  `logging:` in any of the eight compose files. `redflags-ollama` and the
  privileged `seuxdr-manager` (a full Wazuh incl. its own indexer) are both
  uncapped on a 16C/31GB box running 22 containers. No container log rotation
  either, for any of them.
- `start.sh:226-234` `sed -i`s two **git-tracked** files on every start, so the
  worktree is permanently dirty and `git pull` conflicts on upgrade. This is
  contributing to our 143 modified files.

### 6f. DTM Windows-path blast radius — [PROVEN by agent]

Confirms §4 is worse than it looked. tshark, Suricata and Logstash local paths are
dead but *mitigated* by the containerised equivalents. The unmitigated casualty is
**nfstream** (`C:/Python311/python.exe`, `\\Device\\NPF_{...}`): topics
`ad-nfstream` and `ad-hogzilla` never receive data, so **AD's kmeans/nfstream
algorithms are permanently inert.** DTM's whole local tool-orchestration layer is
non-functional; what works is the Kafka consumer plus the REST API.

### 6g. Verified NOT a bug

`anomaly-detection/.../application.properties:237` `spark.master = $spark://172.18.252.171:7077`
looks like a stray `$` on a dev IP, but `SparkConfig.java:26-28` explicitly tests
`startsWith("$")` and falls back to `local[*]`. Intentional. Do not chase it.

---

## 7. "Are the numbers correct?" — the answer, per tool

Audited every displayed count against the field it comes from. **Eight of nine
tools report at least one wrong number.** Verdicts:

| Tool | Verdict |
|---|---|
| SSL checker | **No — structurally always "Secure, 100%"** |
| VSP | **No — unreachable backend fabricates 9.8 CRITICAL** |
| DTMAD | **No — "Promote to known" deletes the device**; simulation hardcoded 0 |
| Darkweb | **No — counts pages fetched, not hits**; Tor timeout renders green |
| Pentest Analytics | **No — see §1** |
| Home dashboard | **No — Security Score pinned at 0 on real data, 100 when backends are down** |
| SIEM (SEUXDR) | Correct while OpenSearch is up; a 502 becomes four zeros under a green banner |
| SQS | **No — every total flatlines at 10,000** |
| Red Flags | **The only tool whose numbers trace to correct SQL counts** |

### The four that are worse than "a wrong number"

**7a. The SSL checker reports every host as Secure, always — [PROVEN, verified myself]**

`backend/sslchecker/app/schema.sql` has no `vulnerable`, `has_issues`, `server`,
`date` or `port` column. The real names are `status`, `server_type`, `scan_date`.
`/api/scans` returns raw `dict(row)` (`app/db.py:94-110`), and
`SSLChecker.js:605-606` does `hosts.filter(h => h.vulnerable)` on it — always
`undefined`. So **vulnerableHosts is 0, secureHosts is every host, and the pie
reads "Secure 100%"** on any data at all.

`/api/host` computes `vulnerable` correctly (`routes.py:263`). Only the list
endpoint and Analytics are blind. A security tool reporting a false "safe".

Compounding it: five vulnerability tiles (`rc4/crime/freak/logjam/sweet32`) are
hardcoded `False` at `routes.py:279-290` and render green **"Safe"**, and POODLE
is unreachable because `protocols.py:180` keeps only keys starting with "TLS",
discarding nmap's SSLv3 table before the test.

**7b. VSP fabricates a 9.8 CRITICAL when its backend is down — [PROVEN, verified myself]**

`VSPDashboard.js:200-208` catches *everything* from `POST /predict` and
substitutes `calculateCVSS(metrics)` over the component's own default state
(`:139-148` = AV:NETWORK / AC:LOW / PR:NONE / UI:NONE / S:UNCHANGED / C:HIGH /
I:HIGH / A:HIGH — exactly 9.8 CRITICAL). The only signal is a `console.warn`.
There is no error state.

It fires on ECONNREFUSED, which is the normal condition during our 10-service
startup. **This may be firing in production right now.**

The single highest-value test in the whole plan is one line:
`page.route('**/predict', r => r.abort())` then assert the badge is not
"9.8 CRITICAL".

**7c. DTMAD "Promote to known" deletes the device — [PROVEN by agent]**

`AssetDiscoveryTab.js:66` sends the discovery row's `id` along with
`typeId: 1`. `AssetCatalogueServiceImpl.java:120-128` copies that id, so `:76`
takes the **update-only** branch at `:77-83`, which writes only name and
description — the DB row keeps `typeId=2`. Then `:110` calls `refreshDiscovery`
(`:324-331`), which deletes every `typeId==2` row with that MAC. The device
vanishes from both tables and every count, and the UI reports success. Fix is one
line in the frontend: omit `id`.

**7d. Hosts Down is structurally always 0 — [PROVEN, verified myself]**

This refines §1a. `chandler.go:34` tags `EndTime` `omitempty` but `NData`/`ZData`
are **not** omitempty. So for a created-but-unstarted scan, `doc["end_time"]` is
nil and Go's `nil != ""` is **true**, while `doc["ndata"]` is always a present
embedded document. `countHosts` (`overviewResults.go:70-83`) therefore increments
`upHosts` for every document and `downHosts` **can never be anything but 0**.

nmap's own authoritative counts sit unused at
`ndata.nmap.runstats.hosts.{@up,@down,@total}` (`structures/structures.go:38-42`).
That is the fix: read what nmap already told us.

### Also confirmed (abbreviated — full list in the agent report)

- **SQS: every "total" card flatlines at 10,000** — no router sets
  `track_total_hits` and all read `hits.total.value` while discarding `relation`.
  Nine more cards are the `.length` of a server-truncated top-N aggregation;
  "Unique Sources" permanently reads **10** and contradicts the identically-named
  real-cardinality card one tab away. Recent-alert tables ignore the time range
  entirely (`dashboard.py:127-141` is `match_all`).
- **Home "Security Score" reads best when data is missing** —
  `UnifiedDashboard.js:728-733`; ZAP medium alerts alone pin it to 0 on any real
  deployment, and with every backend down it reads **100 / "Good"**.
- **Darkweb "found in N unique links"**: N is *pages fetched*, the real hit count
  is parsed and thrown away (`scrap_engines.py:146`), and rows are generated for
  22 hardcoded generic keywords, so a page matching only `password` counts toward
  your search term.
- **"Critical" means two different things on two screens** —
  `utils/exploitSeverity.js` vs a denylist in four exploitation components; the
  code comment at `UnifiedDashboard.js:170-176` admits the migration never
  happened.
- **"Invalid Date" / "NaN days ago"** for any created-but-not-started scan:
  `ScansController.go:53` writes `t.String()`, the runners later overwrite with a
  different format.
- **`NewScanModal.js:202` reads `data.message`; the backend returns `{"error":…}`**
  — so every validation message shows as "Failed to create scan".

### The error-handling pattern behind most of it

`.catch(() => [])` on each individual fetch makes the component's outer `setError`
**unreachable**, so a dead backend renders as a hard `0` presented as a
measurement — under a green status banner. Confirmed in `SIEMDashboard.js`
(`setError` at `:899` is dead code), `UnifiedDashboard.js`, `AssetDiscoveryTab.js`,
`ADConfigTab.js` and `SSLChecker.js`. `components/ui/EmptyState.js` exists and the
whole `components/ui/` directory **has zero importers**.

**No timeout anywhere** — no `AbortController` in any component, and
`app/api/seuxdr/route.js` calls `https.request` with none. A port that accepts TCP
but has not finished its TLS handshake (the normal Go/Spring startup state) hangs
until the OS TCP timeout.

### Test infrastructure, as it stands

- `package.json` has **no `test` script**. The 38 Playwright tests and 2
  `node:test` files have no entry point.
- `playwright.config.js` has **no `webServer`**, so it cannot start the app.
- **No CI** — `.github/workflows` does not exist.
- The existing tests assert presence or `A || B`, never a value.
  `redflags.spec.js:69,124` is `hasLogs || hasEmpty`, which **passes with the
  backend down by construction**.

---

## 8. Authentication: there is almost none — [PROVEN, key claims verified myself]

### 8a. SEUXDR's authentication is a stub, not a gap

`backend/seuxdr/manager/middlewares/authenticate.go:18-22`, verbatim:

```go
// Authenticate is a no-op middleware - authentication has been disabled
func (m *Middleware) Authenticate(c *gin.Context) {
	// No authentication required - pass through all requests
	c.Next()
}
```

`rbac.HasPermissions` has **zero callers** — RBAC is stored and never enforced.
`handlers/user_actions.go:366-371` returns `{"message":"Login successful
(authentication disabled)"}`. mTLS is off on **both** listeners, not just 8081:
`main.go:225-229` never sets `ClientAuth`, and the CA pool built at `:215-216` is
never assigned to `ClientCAs`. This supersedes the narrower `NoClientCert`
finding I reported earlier.

### 8b. Platform-wide state

| Service | Routes | Auth | Authz |
|---|---|---|---|
| pentest | 19 | **none** | none |
| seuxdr 8443 / 8081 | 14 / 2 | **none** (stub above) | none |
| dtmad DTM / AD | ~120 / ~19 | **none** | none |
| sqs | 13 | none | none |
| redflags | 9 | none — API key **commented out**, `main.py:63-66` | none (has rate limit) |
| sslchecker / vsp / darkweb | 7 / 8 / 1 | none | vsp: Flask session only |
| frontend API | 19 | **9 guarded / 10 open** | JWT + admin role where present |

**The frontend is the only part of the platform that checks a credential.** Its
implementation is sound — bcrypt cost 12, rotating refresh tokens, admin role
checks, a per-deployment `JWT_SECRET` at 0600.

### 8c. The exposure question — the one thing I did NOT verify

`frontend/next.config.mjs:10-41` rewrites `/proxy/{darkweb,ssl,pentest,vsp,sqs}/*`
and `/sphinx/{dtm,ad}/*` to the backends, and **a Next.js rewrite forwards every
method**, DELETE included. Whether that is internet-reachable depends on which URL
form prod actually serves, and my two agents disagree:

- the build in *this tree* bakes direct `http://IP:port` URLs (LAN-only), but
- my own prod deploy note records the five client-side backends being repointed to
  same-origin `/proxy/<name>` behind Caddy on 443.

If prod uses the proxy form, then every unauthenticated route above is on the
public internet, and `harden-firewall.sh` does not contain it (it never runs — §6e).
**This is the single most important unknown in this document.** It is one
read-only GET to settle, against prod, and I have not run it. Say the word.

### 8d. The unauthenticated destructive set

Ranked by exploitability. Each is reachable with no credential:

1. `POST /api/agent/deactivate` — **remote fleet shutdown by integer
   enumeration**; the agent self-terminates on its next keep-alive
   (`routes.go:93` → `agent_actions.go:302,316,247-260`).
2. Kafka OAuth secret logged in plaintext (`SmConfig.java:52-53`) and the log file
   served to anyone (`LogController.java:44`). Remote credential disclosure —
   and `backend/sslchecker/C:/logs/dtm.log:42-43` is a committed log containing
   those exact lines, which proves it fires.
3. `POST /sphinx/dtm/instance/save` + any `{instanceId}` route = **SSRF with TLS
   validation disabled** (`ToolRemoteServiceImpl.java:56-58,105-110`).
4. `POST /sphinx/ad/config/save` + `/update/reputation` — **deletes the C&C
   blacklist and refetches from an attacker-supplied URL** (detection evasion).
5. `POST /metasploit/create` + `/start` — **real exploitation of any resolvable
   IPv4**, server running as root.
6. `DELETE /vsp/predictions` — unfiltered `DeleteMany({})`.
7. ~8 **GET-verb deletes** across the asset/port/blackweb catalogues (i.e. the
   detection rule sets), and **no CSRF protection exists** — an `<img>` tag fires
   them.
8. `POST /api/upload/avatar` — no auth at all; `userId` from the form body and the
   extension from the client filename build the write path.

### 8e. Tenancy

Only SEUXDR has a model, and it is **client-supplied and trusted**:
`POST /api/orgs` returns *every* organisation unfiltered
(`user_actions.go:39-40`), and `/api/view/alerts` takes `org_id` from the request
body with the only check being non-empty (`:258-268`). Enumerate, then read any
tenant's alerts. Everywhere else there is no tenancy concept at all —
`chandler.go:36` declares `OrganizationID` and never reads it.

### 8f. The frontend-only delete decision — the facts, not a re-argument

You chose UI-only deliberately. For your judgement:

- Both patched files **still ship the working fetch code** as unreferenced
  functions (`Scans.js:206-217`, `ExploitationScans.js:57-68`), in the client
  bundle. An attacker does not need to craft the request.
- `DELETE /scans/:id` and `DELETE /metasploit/:id` remain fully open.
- **VSP's "Clear All" was never disabled at all** (`VSPDashboard.js:500-505`) and
  calls the unfiltered `DELETE /vsp/predictions`. Its `disabled` attribute is a
  data-state guard, not an access control.

That last one is new information, not a re-litigation of your decision.

### 8g. Credentials and sessions

- **No login is logged anywhere** — no success event, no source IP. That is why
  the earlier deletion could not be attributed to a user.
- **No rate limit on login.**
- Password change does not invalidate sessions — a stolen refresh token survives
  7 days (`users/me/password/route.js:51-55`), though the admin user-delete path
  does clean them up.
- Plaintext credentials in source: `frontend/users.txt`,
  `sqs/app/config.py:7-8` (admin/admin, `verify_certs=False`),
  `redflags/api/database.py:41-42`, dtmad `kafkauser/kafkauser123` in four
  properties files.

### 8h. Cleared — do not re-litigate

- Pentest nmap flags are a **closed allowlist** (`scandoc.go:49-79`) and the
  target allowlist blocks shell metacharacters (`target.go:31-42`). **No command
  injection** — only unrestricted destination.
- sslchecker has real SSRF protection (`routes.py:44-82`).
- VSP's local `calculateCVSS` was brute-forced over all 3,888 metric combinations:
  zero divergences from CVSS 3.1. Only its *inputs* and its *fallback trigger* are
  wrong.

---

## 9. Cross-service seams — the bugs no single-service test can see

### 9a. The pentest server force-removes other services' containers — [PROVEN, verified myself]

`container-handler/chandler.go:40-100`. Every 5 seconds it runs
`docker ps -a --format {{.Names}}` — **every container on the host, not just its
own** — and for any whose status is `exited` it calls
`UpdateContainerStatus(name, "finished", ...)` and then `docker rm -f name`,
unconditionally.

The pentest server is a bare host process (`start.sh:167`) while seven other
stacks are containers on the same host. So **any container from any stack that
exits while the platform is running is force-removed within 5 seconds** — before
anyone can read `docker logs` on a crash, and defeating a deliberate design
decision documented right there in `stop.sh:16-22`:

> `compose stop` instead of `compose down` so containers … survive a
> `systemctl restart`. With `down`, the container is removed, /var/ossec is wiped,
> and the next start triggers a ~10-minute Wazuh re-install (which is also flaky).

That care is silently undone for any container that exits while the platform is
up — including when an operator follows `stop.sh`'s own advice to "use
`docker compose down` directly".

**Correction to the agent's framing:** this does *not* fire during a clean
shutdown. `stop.sh:13` kills the pentest server **before** stopping the compose
stacks, so an orderly `stop.sh` is safe. The exposure is during normal operation.

### 9b. The Red Flags field-name bug is only half fixed — [PROVEN by agent]

The backend fix landed; the React reader never did. `filebeat.yml:7-10,17-20` nests
under `fields` (`fields_under_root: false`) and `raw_log_reader.py:88-93` reads the
nested path correctly **for filtering**, then `:96` returns the document verbatim —
but `RedFlagsDashboard.js:155,236-238,649-650` reads `log.source_host` and
`log.log_type` at the **root**. The Source Host dropdown is therefore permanently
stuck on "All Hosts", expanded rows show empty badges, and JSON export emits
nulls — while *typing* a host into the filter works, because the backend compares
the nested field. That asymmetry is why it reads as a UI quirk rather than a bug.

### 9c. Pipeline seams that drop data silently — [PROVEN by agent]

- **AD alert timestamps are 12 hours wrong for half of each day.**
  `KafkaMessagingSystemServiceImpl.java:32` formats with lowercase `hh` (12-hour,
  **no AM/PM**); `AdAlertServiceImpl.java:74` parses with `HH`, which accepts
  01–12 without throwing. 14:05 is stored as 02:05 — wrong time, wrong sort,
  wrong day bucket. Excellent catch; this is invisible before 13:00.
- **`dtm-package`: 31 fields produced, index 32 read.** `tshark/capture.sh:24-60`
  emits exactly 31 `-e` fields; `PackageFields.java:46` is `HOSTNAME = 32`. The
  resulting exception is swallowed by `KafkaHandler.java:104-106`'s `logPoison`,
  and BlackWeb's throw sits inside `if (blackWebEntity != null)` — so it fires
  *precisely* when a blacklisted DNS query is seen. The dark-web alert can never
  be raised. Latent today: both features are seeded `false`.
- **DTM's own alerts are indexed where nothing can read them.** Five producers
  stamp the Jackson subtype name as `event_type`, but
  `kafka-to-opensearch.conf:13` tests `event_type == "alert"` → false → they land
  in `suricata-*` unflattened, and both readers filter on `event_type=alert` or
  `mirai-alerts*`.
- **The SQS dashboard was built against `seed_data.py`, not the live pipeline.**
  `mirai_stage` and `attack_target` are written only by the seed script, so the
  Stage column is blank and the MIRAI Attack Stages panel disappears entirely.
  `severity_level: "low"` can never occur — the pipeline has no low branch.
- **SIEM "Top Agents" is one bar labelled `Mac.home`.** The manager ingests its
  own agent-queue files as local logs, so `agent.name` is the manager host on
  every alert — and `docker-compose.yml:12` sets `hostname: Mac.home`. The table
  and the chart name agents from different fields. The field that would work,
  `Source.Location`, is declared and never read.
- **Active Response never fires for Windows agents.** `message_processor.go:355`
  uses `([^\[]+)` for the message segment, so any Windows event containing `[`
  fails, and `:364-366` returns an error instead of falling through to the
  forgiving `parseSyslog` path that would have worked.

### 9d. Config that silently does nothing — [PROVEN by agent]

`backend/pentest/.env.example` carries **both** the old spellings
(`POSTGRESQL_IP`, `DOCKER_NETWORK`, `VOLUME_NAME`, `:7-9`) and the ones the code
actually reads (`METAVAS_*`, `:29-31`, read at `metavas/run.go:55,61,64`) — **in
the same file**. Editing the top block looks right and is a no-op. Same shape in
redflags and sslchecker, where five Ollama/poll vars are read but never passed;
the defaults happen to match today.

### 9e. Uploaded avatars and logos 404 until the app restarts — [PROVEN by agent]

Next 15 enumerates `public/` **once at startup** into a Set and gates the
filesystem fallback on `opts.dev`. Production is plain `next start`, so a file
written at request time into `public/uploads/**` is not served. Success response,
correct DB row, file on disk, broken image — **and it works perfectly in
`next dev`**, which is exactly why it survived testing.

### 9f. `deploy.yml` never builds the pentest binary — [PROVEN by agent]

`deploy.yml:237-240` stats `pentest/main.go`, which does not exist — the
entrypoint is `server/server.go` (`Makefile:5` builds `./server`). The task is
always skipped. `deploy.yml` has not been touched since March 2026 while
`install.sh` is current; see §6e.

### 9g. Seam 1 answered: the BSON key divergence is consistent but unguarded

**No live reader relies on the json spelling.** `nmaprun` → `nmap` was the only
one that did, and that is the bug already fixed. `db/db.go` registers no
JSON-tag struct parser, so default BSON naming is confirmed.

But eleven structs in `structures/structures.go` have json tags that differ from
their persisted keys (`@args` → `args`, `@up` → `up`, `alertRef` → `alertref`,
and so on), and `Overview`, `ActiveExploitationScan`, `ServiceInfo`, `Exploit`
and `ExploitLog` are **bson-tag-only and served to the browser as raw `bson.M`**.
Adding a json tag to any of them silently changes the wire keys the frontend
reads. That is a trap worth a comment in the code and a test that pins the wire
format.

### 9h. Retracted after verification — do not chase

`GrafanaDatasource.java:13` is inside a `/* */` block comment, not a live URL.
The sslchecker → `redflags-ollama` network is pre-created with the correct labels
at `start.sh:189-193`, so ordering genuinely does not matter there (this is the
fix I made earlier in the session, confirmed still correct). The
`timestamp`/`@timestamp` split in `opensearch_service.go` is latent, not live —
stock Wazuh maps both as dates.

## Plan

Ordered by value per hour. Items 0-2 are not really "testing" — they are defects
severe enough that testing around them is beside the point.

**0. Settle the exposure question (§8c).** One read-only GET against prod. Every
item below is re-prioritised by the answer. Needs your go-ahead.

**1. [DONE] The three false-negative bugs — a security product reporting "safe" when it
is not.** These outrank everything because they mislead rather than merely
miscount:
   - SSL checker always "Secure 100%" (§7a) — one endpoint's column names.
   - VSP fabricating 9.8 CRITICAL on a dead backend (§7b) — one catch block.
   - Darkweb rendering a Tor timeout as green "no leaks found".
   Each is a small fix plus a one-line Playwright test that aborts the route and
   asserts the badge.

**2. [DONE] DTMAD "Promote to known" deletes the device (§7c).** Silent data loss on a
button users press deliberately. One-line frontend fix.

**3. Decide the auth posture (§8).** Not a test — a product decision, platform
wide, and the largest single item here. `POST /api/agent/deactivate` alone is a
remote fleet shutdown by integer enumeration. Then test it.

**4. [DONE] Golden-file parser tests for the overview (§1, §7d).** Fast, no infra, and
pins behaviour *before* we correct it. Read nmap's own
`runstats.hosts.{@up,@down,@total}` instead of recomputing.

**5. [PARTIAL - sslchecker/vsp/sqs/redflags done, darkweb outstanding] pytest suites for the five Python services (§2).** Protects ~1,200
live-verified fixes that currently have nothing holding them in place.

**6. Fresh-install and restart test on a clean VM (§6).** A restart currently
wipes the DTM database and `stop.sh` cannot stop the pentest stack.

**7. [DONE for the runner; page coverage outstanding] Make the test suite runnable at all (§7).** No `test` script, no `webServer`,
no CI. Then extend Playwright to the 11 uncovered functional pages, asserting
displayed numbers against the API response rather than against screenshots.

**8. [DONE for the two data-losing ones] Cross-service contract tests (§9).** Start with the two that lose data today:
the container reaper (§9a) and the AD 12-hour timestamp (§9c). Then pin the
pentest wire format (§9g) so a json tag can never silently rename a field the
frontend reads.

## Still outstanding from earlier requests

- SEUXDR agent was never installed on the test VM; monitoring never verified.
- Three seuxdr security items parked on your decision: `NoClientCert` on :8081,
  unauthenticated installer download exposing tenant keys, cross-org alert
  read/write.
- Four Red Flags items parked on your decision.
- Training exercise Q1 breaks (14 -> 81) if prod frontend is rebuilt from `main`.
