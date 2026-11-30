# SECUR-EU — session handover

Paste this into a new chat to continue.

## Context

Monorepo `/home/mike/secur-eu/secureu-platform` (GitHub `SecureEU/secureu-platform`).
~470k lines, 5 languages. Main areas: `backend/seuxdr/manager` (Go, SIEM/agent
manager), `backend/pentest` (Go, scanner + metasploit/metavas),
`backend/sslchecker` (Python/Flask), `backend/redflags` (Python, runs Ollama),
`backend/dtmad` (Java, DTM + Anomaly Detection), `frontend` (Next.js 15).

## Environments

| | |
|---|---|
| **Prod** | `secureu.clone-systems.com` → 192.168.3.220 (internal), 38.126.140.75 (public). `sshpass -p 'C!0n3sys' ssh csadmin@38.126.140.75` — use the **public** IP, internal is unreachable off-VPN. Install dir `/opt/secur-eu`. 16 CPU / 31 GB. 15 users (1 admin). |
| **Test VM** | `ubuntu-testing` 192.168.56.112, `sshpass -p 'ubuntu-testing' ssh ubuntu-testing@192.168.56.112`. Install dir `/opt/secureu-platform`. 6 CPU / 21 GB, **kernel 7.0**. Clean install verified end-to-end, 22 containers. |

Sudo on both: `echo <password> | sudo -S <cmd>`.

## Repo state

- `origin/main` = `bc773a1` (PR #10 merged). Only `main` + local `simplify` exist.
- **`simplify` branch: 3 commits, NOT pushed, no PR.**
  - `604b530` simplify: dedupe Ollama client + fix exploitation severity
  - `b19bceb` fix: discriminate Ollama result on response not message
  - `3f86a35` simplify(go): duplicate-first-page fix + ~600 dead lines deleted

## Preferences / working style (observed)

- Terse answers. Lead with the conclusion. No preamble.
- **Verify on the VM before claiming anything works.** The user asks "is it
  really working?" and has caught over-claiming more than once.
- Be explicit when correcting an earlier statement; don't quietly revise.
- Ask before destructive/prod actions; the user approves scope explicitly.
- The user merges PRs themselves unless they say otherwise.

## Hard-won facts (do not rediscover)

- **A loopback-published docker port is unreachable from inside a container.**
  Measured: host 200, container 000. Containers must share a network.
- Flask `/api/ask` uses `get_scan()` = **flat sqlite row** with JSON-text
  columns. `/api/host` returns a *nested* shape. They are different.
- metavas writes exactly 3 statuses: `Remote Admin`, `Exploited but without
  Access`, `No Access`. Nothing else. Matching on `session|shell|meterpreter`
  never fires — those words are in `logs`, one layer down.
- `scans.db`/image rebuilds: sslchecker now uses a volume; rebuilding other
  containers may still wipe state (Wazuh lives in `seuxdr-manager:/var/ossec`,
  **not** volumed — a container recreate costs a ~10 min reinstall).
- `pkill -f <pattern>` matches your own ssh command line. Killed sessions twice.
- `docker cp` into a running container does **not** update the host source; the
  next `--build` silently reverts it.
- zsh eats `$ref:frontend/...` in `git show` — use `"${ref}:path"`.

## Completed this session

**Merged to main:**
1. SIEM/dashboard perf — server-side OpenSearch aggregation (`/view/alerts/stats`).
   Prod: 79.7 MB / 5.3 s → 2.6 KB / 0.07 s per dashboard load.
2. Native `bcrypt` replacing `bcryptjs`. 30 concurrent logins 11.9 s → 0.77 s,
   site stays responsive (4 ms p50). Deployed to prod, hashes interchangeable.
3. Exploitation report `. . . .` rows fixed (msf `\_ target:` sub-rows). Prod
   binary was 7 weeks older than the fix. Deployed; 16 junk rows moved (not
   deleted) to `exploit_target_subrows`.
4. **5 clean-install blockers** (found by wiping the VM to zero and installing
   `main`): `frontend/.env` root-owned so the build couldn't read `JWT_SECRET`;
   module-scope env throws killing `next build`; `mongo:latest` crash-loops on
   kernel ≥6.19 (pinned 8.2); `TimeoutStartSec=3600` killed the backend at 60
   min mid-install (now 10800); Spark 3.5.7 vs netty 4.1.49 killed Anomaly
   Detection on **every** host (pinned `netty.version` 4.1.96).
5. SSL "Ask AI" → local Ollama (`llama3.2` via `redflags-ollama`), no API key,
   no data leaves host. Prompt 1742→219 tokens (155 s → 52 s). Streaming NDJSON:
   first token **1.5–2.5 s**. gunicorn replacing Flask dev server (which served
   the Werkzeug console). `scans.db` on a volume.

**On `simplify`, unpushed:** shared `frontend/utils/exploitSeverity.js`;
deduped Ollama client; `getByQuery` duplicate-first-page fix; ~600 dead Go lines
deleted (`configuration_service.go` 1512→1073, `metasploitExploitation.go`
356→207, `VolumeManagementSDK.go`); GORM SQL logging gated behind
`SEUXDR_DB_DEBUG`; `GetLatestServerCert` error string.

## Corrections made (so they aren't re-asserted)

- The `_doc` tiebreaker was **not** the cause of duplicate alerts. `getByQuery`
  re-fetched page 1 because `lastSort` started empty. Fixed in `3f86a35`.
- The dashboard `critical` count never worked: the regex matched none of the 3
  real statuses. Fixed via `exploitSeverity.js`.

## Open / next steps

**Immediate**
1. Push `simplify`, open PR, merge.
2. **Deploy to prod** — prod has none of the SSL/Ollama work and is ~2 months
   stale on sslchecker. Two sharp edges: recreating `redflags-ollama` to publish
   its port restarts a live service; prod's `scans.db` lives *inside* the
   container, so copy it onto the new volume first or lose scan history.

**Known, unfixed (from the Go review — all real, none safely done in a cleanup pass)**
- `log.Fatal(err)` at **40 sites** incl. HTTP handlers and the `MonitorContainer`
  goroutine — a transient Mongo error kills the pentest API process. *Highest
  risk-reduction per line.*
- metavas serialises results to text and `runner/metasploitParser.go` regexes
  them back (~250 lines). Why the `{}` fix had to be made twice.
- Active response pulls **every** log line every 30 s then filters `rule.level`
  in Go; `MIN_RULE_LEVEL` is parsed but never reaches the query (~99% waste).
- Mongo list endpoints: `Find(ctx, bson.M{})` no projection/limit, returns raw
  msfconsole transcripts to the dashboard.
- `updateservice.go/` — 266 unreachable lines duplicating `agentversionservice`.
- 16 GORM repos × 5 identical methods (~350 lines).
- Per-request OpenSearch `http.Client` + `manager.yaml` re-read from disk.
- `SanitizeAndValidateInput` vs `ValidateOSAndArchitecture` platform tables have
  drifted (`darwin` vs `macos`, `riscv64`) — possible live gap.
- `/api/ask` (non-streaming) now has no in-repo caller. Keep or delete?
- Multiscan marks `finished` when nmap completes while ZAP still runs.
- Exploitation capped at 5 exploits; `${log.logs}` unescaped in
  `ExploitationReportGenerator.js:369`.
- sslchecker concurrency: 1 gunicorn worker × 8 threads, AI request holds a
  thread for its duration. Fine for 15 users, not a crowd.

---

# Session 2 — 2026-10-15

## Branch `simplify-backend` (off `simplify`), 9 commits, NOT pushed, no PR

    680e83d simplify(seuxdr): delete manager_front and its wiring
    04123c9 simplify(manager): delete four unreferenced packages/files
    cc9e5e7 fix(seuxdr): build the macOS agent to the right path, finish the suite
    1cd6d08 test(seuxdr): fix fixtures that never ran, force TEST env under go test
    ade6990 test(seuxdr): make the manager test suite runnable again
    6ae800c chore: untrack 36 .pyc files and ignore Python bytecode
    8f80451 simplify(dtm): delete the unreachable Logstash line throttler
    a27470c perf(agent): stop reading every monitored log file for a discarded hash
    d7d92db simplify(go): delete 15 unreferenced GORM scope builders

seuxdr vs main: **91 files, +243 / −9138**.

## Verified on the test VM (2026-10-15)

Built in-container with cgo, binary swapped, `seuxdr.service` active.
Endpoints identical to a baseline captured on `main` first:
`/api/login` 200, `/api/view/agents` 200, `/api/orgs` 200,
`/api/view/alerts` 500 (empty body). Ports 8443 + 8081 listening, no panics.
`start.sh`'s edited region ran under `set -e` → exit 0.
**VM was restored to `main` fdb684a afterwards; nothing left behind.**

## Two traps hit while verifying — do not repeat

1. **The manager MUST be built with `CGO_ENABLED=1`, inside the container.**
   The VM host has no gcc, so `go build` silently produced a CGO_ENABLED=0
   binary and the manager crashed on boot:
   "go-sqlite3 requires cgo to work. This is a stub".
2. **`cp` over the running binary fails with "Text file busy"** and the
   service keeps running the OLD code — the endpoint tests then look
   perfect and mean nothing. Always `systemctl stop` first and compare
   `md5sum` before trusting any result.

## Test suite — now works, was dead

`go test -p 1 ./manager/...` → **8 of 8 packages pass**.
`-p 1` is required: five packages `os.Chdir` into `manager/` and share
`certs/` + `storage/` by relative path.
Mocks: `go generate ./manager/...` (gen-mocks.sh was deleted as duplicate).

Running it surfaced a real production bug, now fixed: **PROD-mode macOS
agent generation never produced a binary** (`configuration_service.go`
darwin branch prefixed ".." to an already-absolute path).

## Correction to CODEMAP §9.6

`ValidateOSAndArchitecture` **does** handle macOS — line 619 is
`"macos": "darwin"`. The real drift: `SanitizeAndValidateInput` accepts the
literal `"darwin"` plus `x86_64/386/arm/riscv64`, none of which the other
table's keys accept.

## Open decisions (nothing blocked on me)

1. **Go manager RBAC** — `/api/users`, `/api/create/user`,
   `/api/agent/activate` etc. now have **no caller at all** since
   manager_front is gone. Real users live in MongoDB behind the Next.js app.
   Keep that SQLite RBAC or delete it (sizable second deletion)?
2. `manager/db/roles.go` + `role_permissions.go` model `roles` /
   `role_permissions` / `permissions` tables that exist in **no migration**
   and have no production callers. Deleting roles.go breaks
   role_permissions.go, so the cluster needs a decision.
3. `backend/seuxdr/readme.md` still documents the deleted frontend in 7 places.
4. Held Tier A items: AD scheduler 1s→60s, 67 MB duplicated Suricata rules,
   agent↔manager crypto dedup (PKCS1-vs-PKCS8 drift would invalidate
   existing agent keys — needs a migration story).

## seuxdr is simplified, NOT optimized

Only one perf change landed (the agent file hashing). Still open and
confirmed present:
- `opensearch_service.go:44,54` — new `http.Client` **per request** and
  `manager.yaml` re-read from disk **per request**.
- `MIN_RULE_LEVEL` is parsed/validated but never reaches the OpenSearch
  query; active response still pulls every log line every 30 s (~99% waste).
- agent: 3 autocommit SQLite txns per log line, unbounded backlog load on
  reconnect, `ListenWSAR` busy-spins a core when the socket is marked down.
- 16 GORM repos x 5 identical methods (~350 lines).
