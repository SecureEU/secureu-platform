# Code map — pending change set on `simplify`

Scope: the 13 files in `git diff main...simplify` (3 unpushed commits), plus the
prod deploy those changes imply. **Read-only. No edits made.**

Every claim below is either **[PROVEN]** with a file:line I read this session, or
**[UNPROVEN]** and called out as such.

---

## 1. The biggest thing I got wrong before today

**There are TWO frontends consuming the SIEM alerts API, not one.**

| | |
|---|---|
| `frontend/` | Next.js 15, the product UI. Sends `size`. |
| `backend/seuxdr/manager_front/` | React/Vite/TypeScript, a separate SPA. **Does not send `size`.** |

- **[PROVEN]** `manager_front/src/utils/uris.ts:21` → `GET_ALERTS_URI = ROOT_URI + "/api/view/alerts"`, called via `requests.ts:17 fetchAlerts` from `pages/logPage.tsx:334` and `:350`.
- **[PROVEN]** `manager_front/src/utils/types.ts:32-38` — `OpenSearchQuery` has only `org_id`, `gte`, `lte`. No `size`, no `group_id`.
- **[PROVEN]** `logPage.tsx:68-75` — `processData` does `rawAlerts?.data?.forEach` and pushes into an array. **No de-duplication by `_id`.**

### Consequence

`manager_front` always takes the **unbounded** path through `getByQuery`, which
(before my fix) returned page 1 twice. So its alert table and its 24h bar chart
have been showing inflated counts.

**My `getByQuery` fix therefore changes `manager_front`'s displayed numbers** —
they drop by up to 10,000 rows (one page). This is a correction, but it is a
visible behaviour change in a consumer I did not know existed when I made the
change, and nobody has looked at it.

- **[UNPROVEN]** Whether `manager_front` is actually built and served in
  production. `backend/start.sh:218` rewrites its `.env` (`VITE_ROOT_URI`), which
  implies it is meant to run, but I found no Dockerfile/compose/static-serve
  reference, and **prod SSH timed out before I could check for `dist/`**. Must be
  confirmed before deploy.

---

## 2. `backend/seuxdr/manager/api/opensearchservice/opensearch_service.go`

My change: seed `search_after` from the already-fetched first page.

### Call graph — [PROVEN]
```
main.go:88            NewOpenSearchServiceFactory ──► activeresponseservice (long-lived)
handlers/user_actions.go:226, :258   NewOpenSearchServiceFactory (per request)

interface (L23-27): Search, SearchWithoutOrgFilter, Stats, getByQuery
  Search (L64) ──► getByQuery (L89)        ◄── I CHANGED THIS PATH
  SearchWithoutOrgFilter (L106) ──► its OWN loop (L161-171)   ◄── UNTOUCHED
  Stats (L454) ──► no paging
```

- **[PROVEN]** `SearchWithoutOrgFilter` builds its query then enters the loop with
  no prior request (L161-171), so it never had the double-fetch. **The active
  response path is unaffected by my change.** This matters: active response
  executes firewall rules, and I did not alter what it sees.
- **[PROVEN]** The `OpenSearchService` interface signature is unchanged, so no
  caller or mock needs regenerating. `go vet` clean.

### Blast radius
- `frontend` SIEM + dashboard — **[PROVEN]** both send `size`
  (`SIEMDashboard.js:870`, `UnifiedDashboard.js:141`), so they hit the bounded
  short-circuit and are **unaffected**.
- `manager_front` — affected, see §1.

### Hidden side effect — [PROVEN]
`openSearchService` stores results on the struct (`RawAlerts`, `Alerts`) rather
than returning them. `getByQuery` writes them; `Search` reads them back. This is
only safe because handlers construct a fresh service per request
(`user_actions.go:226`). But `main.go:88` passes **one long-lived instance** into
`activeresponseservice`. Two different lifetimes over mutable shared state. I did
not change this and I am not proposing to without a separate discussion.

---

## 3. `backend/sslchecker/` — AI path

### Routes — [PROVEN] `app/routes.py`
```
L13 /api/scan  ┐ same handler
L14 /api/check ┘  ──► L43 analyze_with_ai(...)     ◄── SEE DEAD CODE BELOW
L174 /api/ask         ──► L193 get_ai_overview
L196 /api/ask/stream  ──► L224 stream_ai_overview  ◄── the only live AI path
```

### DEAD CODE — [PROVEN]
- `routes.py:19` reads `data.get("generateAI")` (**camelCase**).
- A repo-wide grep for `generate_ai` / `generateAI` returns **only those two
  backend lines**. Nothing sends it.
- `SSLChecker.js:874` posts exactly `{ hostname, port }`.

**Therefore `analyze_with_ai` is unreachable from the UI, and the `ai_analysis`
column is always the placeholder string.** My `_trim` / `indent=2` optimisation in
commit `604b530` is on a dead path. It is harmless but it buys nothing today.

Also note: in my VM testing I sent `"generate_ai": false` (snake_case) — a key the
backend never reads. **That test proved nothing about this path either way.**

- **[PROVEN]** `/api/ask` (non-streaming) has **zero** callers in the repo; only
  `/api/ask/stream` is used (`SSLChecker.js:62`).
- **[PROVEN]** `/api/check` has zero callers outside `routes.py`.

### Where `_trim` would help if the path were live — [PROVEN]
`app/services/certificate.py:80-81` returns `rsa_modulus_n`/`rsa_modulus_e`, and
`routes.py:23` passes that dict in. **But** the line reads
`... if key_type == "RSA" else None` — so for **EC** certificates (github.com is
EC) those are already `None` and the only saving is dropping `indent=2`. My
earlier "~200 tokens of digits" claim holds **only for RSA certs**.

### `_summarise_host_data` — the shape hazard
- **[PROVEN]** `/api/ask` uses `get_scan()` → a **flat sqlite row**
  (`host`, `ssl_version`, `cipher`, `header_values` and `protocols` as JSON text).
- **[PROVEN]** `/api/host` returns a **nested** dict (`certificate`, `headers`,
  `protocols`, `scan`, `subjects`).
- These are different shapes. I wrote the summariser against the wrong one once
  already. The fallback at the top of the function returns the raw dump if
  neither `host` nor `ssl_version` is present — **silently**, with no log, so a
  schema change degrades to a 90-second answer that looks like "the model got
  slow".

---

## 4. `frontend/utils/exploitSeverity.js` (new) + `UnifiedDashboard.js`

- **[PROVEN]** Consumers of the new helper: **exactly one** —
  `UnifiedDashboard.js:10`. Rendered by `app/page.js:7,47` (the site root `/`).
- **[PROVEN]** The four exploitation components were **not** migrated and still
  inline their own predicate — `ExploitationReportGenerator.js:30,46,398`,
  `ExploitationDetails.js:139,293`, `ExploitationScans.js:113`,
  `ExploitationResults.js:52`.
- **[PROVEN]** Those inline checks test `!== 'No Access' && !== 'Failed'`, and
  `'Failed'` is a status the Go writer never emits
  (`metasploitExploitation.go:338,341,344` write only `Remote Admin`,
  `Exploited but without Access`, `No Access`).

**So the dashboard and the exploitation screens now disagree by construction:**
the dashboard counts `Exploited but without Access` as *high* and `Remote Admin`
as *critical*; the exploitation screens count **both** as simply "successful".
That is a deliberate narrowing on my side, but it is a divergence that exists
today and is not covered by any test.

- **[UNPROVEN]** Whether anyone reads those exploitation-screen counts as
  authoritative. I have not asked.

---

## 5. Deletions — all verified

| Deleted | Proof |
|---|---|
| 7 helpers in `metasploitExploitation.go` (−149) | **[PROVEN]** repo-wide grep: **0 refs each**, incl. tests. The two apparent callers of `isContainerRunning` were inside `waitAndGetContainerLogs`/`stopContainer`, themselves dead. |
| `configuration_service.go` L1074-1511 (−438) | **[PROVEN]** `grep -vE '^\s*//|^\s*$'` over that range → **0 non-comment lines**. Live `*WithVersion` functions untouched; `go build` passes. |
| `VolumeManagementSDK.go` (−42) | **[PROVEN]** only one real line: `package contain`. |
| `app/services/requirements.txt` | **[PROVEN]** Dockerfile copies only the top-level `requirements.txt`; `openai` has no importers left. |

Both Go modules build; `go vet` clean; `go test ./runner/... ./metavas/...` passes.

---

## 6. `db/db.go` — GORM log level

- **[PROVEN]** Exactly one `gorm.Open` in the manager (`db.go:77`). No other
  `LogMode` call. Blast radius is the whole manager's SQL logging, nothing else.
- **Side effect to accept:** anyone currently diagnosing by reading SQL from
  stdout loses that until they set `SEUXDR_DB_DEBUG=1`. Not documented anywhere
  yet — **no README or .env.example mentions this new variable.**

---

## 7. `helpers.go` — `GetLatestServerCert`

- **[PROVEN]** One caller: `mtls.go:503`. No code anywhere matches on the error
  text (`grep "the CA list is empty"` → only the definition + my comment).
  Changing the string is safe.

---

## 8. What the prod deploy would touch (not yet done)

- **`redflags-ollama` must be recreated** to publish `127.0.0.1:11434`. It is a
  live service, up ~2 months, that `redflags-detector` depends on
  (`docker-compose.yml` `depends_on: ollama: condition: service_healthy`).
  Model data is on the named volume `redflags_ollama_data`, so no re-download —
  but the detector will see it go away briefly.
- **`sslchecker` scan history lives inside the container on prod.** The volume is
  new in this change set. Recreating without copying `scans.db` onto the volume
  first **destroys prod's scan history**.
- **[UNPROVEN]** Prod's current `scans.db` size/row count — SSH timed out.

---

## 9. Everything I am still guessing about

1. **Is `manager_front` deployed?** `start.sh:218` configures it; I found no
   serving mechanism and could not reach prod. *Decides whether §1 matters.*
2. **Prod's `scans.db` contents** — unverified, and the deploy can destroy it.
3. **Does anyone rely on the exploitation screens' counts** agreeing with the
   dashboard? Not asked.
4. **Is `analyze_with_ai` meant to be reachable?** Someone wrote `generateAI` and
   a UI checkbox is referenced in the old placeholder string. Either the UI lost
   it or it was never wired. I do not know which.
5. **Whether the `_doc` tiebreaker is still needed** now the real duplicate cause
   is fixed. It is harmless and theoretically correct, but I have not proven
   duplicates occur from timestamp ties in this data.
6. **`SanitizeAndValidateInput` vs `ValidateOSAndArchitecture` platform drift**
   (`darwin`/`macos`, `riscv64`) — reported by a review agent, **I have not read
   those lines myself.**
7. **The 40 `log.Fatal` sites** — reported by a review agent; I verified the
   pattern exists but have not personally read all 40.

---

## Recommended order, if approved

1. Answer §9.1 (is `manager_front` served?) — it is the only item that changes
   whether the pending diff is safe to merge as-is.
2. Decide §4: migrate the four exploitation components to the shared helper, or
   accept the divergence and document it.
3. Decide §3: wire `generateAI` or delete `analyze_with_ai` + `/api/check`.
4. Then merge, then deploy with the `scans.db` copy step first.

---

## 10. Resolved 2026-10-14 (items §9.1 and §9.2)

### §9.1 — `manager_front` is NOT served. **[PROVEN]**

- `backend/seuxdr/docker-compose.yml` declares **one** service, `manager`. No
  frontend service, no `:8080` mapping.
- `git log --follow` over that file: **all 7 revisions back to the initial
  release `4d2e15e` lack any `manager_front` reference.** It was never wired in
  this repo.
- Repo-wide: **no compose file anywhere references `manager_front`**
  (`git ls-files | grep docker-compose | xargs grep -l manager_front` → empty).
- `backend/seuxdr/manager_front/Dockerfile` + `nginx.conf` exist but nothing
  invokes them. They are inherited from the upstream standalone SEUXDR project.
- `backend/seuxdr/setup-docker.sh:556` runs
  `sed "s|\"[0-9]*:8080\"|\"$PORT_FRONTEND:8080\"|" docker-compose.yml` — a
  **no-op**, because no `:8080` mapping exists. That dead sed is the fossil of
  the frontend service this installer still expects.
- Live hosts: **no nginx/frontend container on either.**
  - Test VM (192.168.56.112): 22 containers, none serving a frontend.
  - Prod (192.168.3.220): 24 containers, `grep -iE "nginx|front"` → NONE.

**Consequence: §1 is moot.** `manager_front` is dead code, not a live consumer.
The `getByQuery` fix changes no shipped UI's numbers — `frontend/` sends `size`
and takes the bounded short-circuit. **The pending diff is safe to merge as-is
on this axis.**

Follow-up (separate from this change set): `manager_front/` is ~an entire
unbuilt SPA carried in the repo, and `setup-docker.sh` still assumes it runs.
Delete-or-wire is a decision for its own PR.

### §9.2 — prod `scans.db`: 5 rows, 24,576 bytes. **[PROVEN]**

- `docker inspect sslchecker-backend --format '{{json .Mounts}}'` → `[]`.
  Confirmed: no volume, the file lives in the container layer.
- `/app/scans.db` = 24,576 B, mtime 2026-10-06.
- Table `scans`: **5 rows.**

So the deploy hazard is real but trivial — one `docker cp` of a 24 KB file with
5 scans, not a history-loss event. Still do it, but it is not a blocker.

### Prod/VM connectivity note

Prod answers on the **internal** IP `192.168.3.220`. The public IP
`38.126.140.75` timed out (port 22 unreachable) — the reverse of what
HANDOVER.md records. Use the internal IP.
