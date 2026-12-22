# Architecture

[← Documentation index](README.md)

Port-Light is a single-process FastAPI app that serves a static UI and a JSON API. Configuration lives in JSON; optional history, agent events, and troubleshooting reports use local SQLite. There is no message queue or frontend build step.

## Tech stack

- Backend: Python 3.11+ (CI covers 3.11–3.13), FastAPI, Uvicorn, stdlib SQLite, pure-stdlib Ed25519 Supporter Key verification (`backend/supporter.py`)
- Troubleshooting workbench: `backend/analysis/` (local deterministic checks, session-scoped SQLite reports, and optional BYOK provider runtime)
- Automation clients: `port_light_client/` (zero-dependency CLI and MCP stdio adapter)
- Frontend: static HTML/CSS/JS (native ES modules, no bundler)
- Container image: `python:3.12-slim` + `iproute2`

## Module layout

`backend/main.py` initializes the FastAPI application, occupancy monitor, and shared allocation services. `backend/routes/` groups HTTP endpoints by domain (`configuration.py`, `claims.py`, `occupancy.py`, `peers.py`, `diagnostics.py`, `observations.py`, and `observation_batches.py`). Route modules receive the initialized runtime during application assembly and do not import `backend/main.py`.

Compose discovery and tree caching live in `backend/compose_scanner.py`. `compose_documents.py` handles YAML decoding and document merging, `compose_ports.py` parses published and exposed port syntax, and `compose_limits.py` enforces per-scan expansion budgets. `backend/analysis/` holds the bundled local troubleshooting workbench, evidence/report store, and optional BYOK provider adapters (mounted by `backend/analysis_host.py`). `backend/supporter.py` implements offline Ed25519 Supporter Key validation with no outbound network access.

The frontend uses native ES modules under `frontend/js/` without a build step: `settings-peers.js`, `settings-appearance.js`, `settings-automation.js`, `settings-analysis.js`, `settings-supporter.js`, and `settings-format.js` split the Settings views; `scan-warning.js` renders scanner diagnostics disclosures; `supporter-header.js` drives the Harbor Beacon header nameplate; `ui-links.js` and `workspace.js` mount registered local extensions; `management.js` owns the local Conflicts, Reservations, and Port Rules pages; and `port-groups.js` groups occupancy rows without mutating port identities. Collapsed ranges materialize their individual cards only when expanded.

## Occupancy monitor

`backend/occupancy_monitor.py` owns the latest completed scan, classified-response cache, state fingerprint, history observation, webhook observation, and SSE change signal. FastAPI starts it during lifespan and waits for the first attempt up to `PORT_LIGHT_SCAN_TIMEOUT_S` (default 10 seconds, clamped to 1–60). An unavailable first snapshot leaves `/api/health` reachable while occupancy endpoints return `503`. Its status interface exposes aggregate freshness and Compose completeness without triggering scanner I/O; `backend/doctor.py` consumes that interface for Setup / Doctor.

Each scan combines:

1. `backend/docker_scanner.py` — container list, inspect cache, and published ports
2. `backend/port_scanner.py` — listening TCP/UDP sockets, preferring host-network container PIDs for attribution
3. `backend/compose_scanner.py` — declared host and LAN ports in Compose files
4. `backend/port_store.py` — manual entries, reservations, port rules, and hidden entries from one JSON snapshot
5. `backend/classification.py` — status, source type, conflicts, rule violations, and known-service metadata

The monitor scans at `REFRESH_MS` (default 5 seconds, clamped to 1–30 seconds), even when no browser is connected or UI auto-refresh is disabled. It records complete host snapshots before applying request-specific ranges or hidden-port filtering. History failures appear in `/api/health` degradations; history reads return `503` when SQLite is unavailable. Each enabled source reports `ok` or `failed`; sources omitted from `PORT_LIGHT_SCANNERS` report `disabled`. A failed source retains its previous rows for the same scan configuration. Incomplete or truncated Compose scans count as failures. Failed observations never advance history or webhook baselines and cannot be used for allocation. `summary.scan_complete` is true only when every enabled source succeeds and the snapshot is current. With incomplete data, `summary.free` is `null` and unconfirmed visible rows use `status: "unknown"`.

HTTP occupancy, detail, suggestion, and metrics routes read the latest completed snapshot and never wait on an active scan. A snapshot older than two scan intervals (at least 4 seconds), or built with outdated scan settings, carries `summary.stale: true`; suggestions, contiguous-run planning, and batch reservations reject it with `503`. Manual and hidden-port API writes reclassify the current snapshot immediately without rescanning Docker, listeners, or Compose. Hand edits and lease expiry are picked up by background scans and stored-state revision checks.

Scanner I/O runs outside the publication lock. One daemon worker executes each refresh, including publication and observation, keeping blocking I/O off the ASGI event loop. The worker reloads user state before publishing so concurrent API writes survive an in-flight scan. Observations run outside the publication lock in publication order; up to 128 pending observations are queued while a worker is blocked, and overflow drops the oldest entry and reports degradation. Writes publish immediately without waiting for history or webhooks. The refresh deadline bounds startup and waiting, and cancellation bounds shutdown. A timed-out worker keeps its slot until it exits rather than spawning unbounded threads, and deadline/lifespan checks discard late results before publication. Because Python cannot interrupt a blocked filesystem call or an active SQLite write, a permanently stuck worker requires restoring that resource or restarting the process.

Range/visibility responses and ETags are cached per snapshot (up to 128 cached ranges). `If-None-Match` accepts strong tags, weak tags, comma-separated lists, and `*`. Scanner output is sorted before hashing. A changed fingerprint broadcasts an SSE `refresh` hint containing no occupancy data; clients then fetch `/api/ports` with their own authorization. The UI retains periodic ETag polling to recover from missed hints and refresh peers.

The UI filters, sorts, and searches in the browser. Hidden rows are filtered server-side when `AUTH_*` or `HIDDEN_UNLOCK_PASSWORD` is configured (`backend/auth.py`). IP/protocol normalization and safe HTTP URL handling live in `backend/netaddr.py`.

Optional HTTP Basic Auth wraps every path except `/api/health`. `csrf_middleware` enforces same-origin `Origin` / `Sec-Fetch-Site` checks on mutating `/api/*` requests (`POST`, `PUT`, `PATCH`, `DELETE`). `/api/health` stays open to container probes; when Basic Auth is configured, anonymous responses omit degradation scopes that could reveal peer names or relative Compose paths. Responses set `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, `Cross-Origin-Opener-Policy`, `Cross-Origin-Resource-Policy`, and `Content-Security-Policy` (`script-src 'self'`; pre-paint appearance setup loads from `/static/boot.js`). `/api/*` uses `Cache-Control: no-store`, `/static/*` is long-lived (`?v=` busts), and `/` is `no-cache`. `GET /api/ports` returns an `ETag` and answers `304` when occupancy is unchanged.

## Listening ports

Order of attempts:

1. **`/host/proc/1/net/{tcp,tcp6,udp,udp6}`** — used in the published Docker image when `/proc` is mounted at `/host/proc`. `/host/proc/net` is the *container* namespace; PID 1 is the host init network namespace.
2. **`ss -tulnpH`**, then **`ss -tulnp`** — bare metal or `network_mode: host`. `-n` keeps well-known ports numeric (`:ssh` is otherwise dropped). Service names are resolved as a fallback.
3. **`lsof`** — TCP listeners and bound UDP sockets on macOS.
4. **Local `/proc/net/*`** — last resort on a trusted host network namespace. `/host/proc` inode → `/proc/<pid>/comm` fills process names when `ss` is not used.

The Host scanner pill is green for `/host/proc/1/net/tcp`, local `/proc/net/tcp` on a non-container host, or `ss` when the process looks like host netns (`docker0` or multiple host NICs). A bridge container without that mount stays red even though `/proc/net/tcp` exists. An untrusted or unreadable host table fails the source and never falls through into container-local listeners. `/api/health` reports `listen_source`: `host_proc`, `ss`, `proc`, or `none`.

UDP bound sockets (`st=07` in proc, `UNCONN` in `ss`) are included. Scoped IPv4/IPv6 interface suffixes (`%zone`, e.g. `fe80::1%eth0` or `127.0.0.1%lo`) in `ss` and `lsof` output are stripped during address parsing so interface-bound listeners normalize cleanly. Duplicate listen entries (IPv4 + IPv6, TCP + UDP, or `0.0.0.0` + a specific address) collapse to one map key: the port number. The payload keeps `ips`, `protocol` (`tcp`, `udp`, `sctp`, or a comma union across listen, Docker, and Compose; SCTP does not clash with TCP), and `bind_scope` (`public` / `lan` / `link` / `localhost`). Bind scope unions listen addresses with Docker `HostIp` and Compose `host_ip` (a loopback listen never hides a `0.0.0.0` publish). An empty `/host/proc` listen table is authoritative (no fall-through into the container netns). If `/host/proc` is mounted but `/host/proc/1/net/tcp` is missing, the listen scan stops without falling through to `ss` or local `/proc`. `ss` `tcp6`/`udp6` `*:port` normalizes to `::`, not `0.0.0.0`.

## Observability and notifications

- **Degradations (`backend/degradations.py`):** Records degraded scans and runtime failures (Docker daemon unreachable, untrusted listen table, `ss` failure, invalid data file, unreadable Compose file, webhook or history errors). Each distinct failure logs one rate-limited line on the `port-light` logger (`PORT_LIGHT_LOG_LEVEL`, default `warning`), and the newest five events appear in `/api/health` under `degradations` (with `scope` omitted while Basic Auth or hidden ports are locked).
- **Webhooks (`backend/webhooks.py`):** Optionally POSTs `{"event", "port"}` to an operator-configured `WEBHOOK_URL` on edge-triggered transitions into `used` (`new_listener`) or Compose conflict (`conflict`), re-arming once a port leaves either state. Configuration is env-only (`WEBHOOK_URL`, `WEBHOOK_SECRET`, `WEBHOOK_EVENTS`, `WEBHOOK_COOLDOWN_S`). Delivery is fire-and-forget with a 3-second timeout, no retries, and redirects and environment proxies disabled.
- **Prometheus metrics (`GET /api/metrics`):** Enabled only when `METRICS_ENABLED=1`. Serves a Prometheus text exposition of occupancy aggregates (`used`, `configured`, `free`, `hidden`, degradation count, Compose files scanned/incomplete, `port_light_up`, `port_light_ready`) computed from the latest snapshot. Passes through Basic Auth like every non-`/api/health` route and zeroes hidden counts while hidden ports are locked.

## Docker

`docker.from_env(timeout=3)` talks to the mounted socket with a 3-second request timeout. An unavailable client or failed container list fails the Docker source.

`backend/docker_scanner.py` uses a bounded summary-fingerprint inspect cache (max 512 entries, cleared on client reset) so steady-state scans re-inspect only containers whose list-summary fingerprint changed, plus active `host` / `ns:` / `container:` joiners and their targets so live PIDs stay current. Ephemeral containers removed between listing and inspection (`NotFound`) are skipped cleanly instead of failing the scan.

Port mappings come from `HostConfig.PortBindings`, then `NetworkSettings.Ports`. An empty or `0` `HostPort` on one address family reuses a sibling assignment on the same spec (typical dual-stack `-P`). Empty `HostIp` is dual-stack (`0.0.0.0` and `::`). Unassigned ephemeral publishes stay off the map until Docker populates `NetworkSettings.Ports`. After a host port is assigned, a later stopped inspect with `HostPort: 0` retains the last mapping in memory (LRU, 256 container IDs; including when a static publish remains and only the ephemeral `HostPort` zeroes) so amber occupancy does not flicker out across restarts.

`network_mode: host` and `network_mode: ns:/proc/1/ns/net` (or any `ns:` path sharing the host PID 1 netns inode, matched while preserving path case):

- `Config.ExposedPorts` is **configured** occupancy (declared), not `used`, unless a listener or matching container PID/inode is active.
- Running host-network containers walk `descendant_pids()` once per container (cap 256 via `task/*/children`) and collect socket inodes per PID directly from `/host/proc/<pid>/fd`, so worker processes inherit container attribution in a single `/proc` pass. Only host-network PID trees are preferred when naming `/host/proc` sockets; a bridge container's PID cannot claim a host listen.
- `network_mode: container:…` joiners of a host-network target share the same netns handling (case-preserving target match by exact name/ID or unique ID prefix of at least 12 characters), including the joiner's `ExposedPorts`. Joiners of a bridge container are not matched by inode because inode numbers are per-netns. Arbitrary `ns:/var/run/docker/netns/<id>` counts as host only when it resolves to the host netns.

`macvlan`/`ipvlan` networks: `ExposedPorts` plus network IPv4/IPv6 addresses (including `IPv6Address` prefixes, secondary addresses, and `IPAMConfig` static IPs when runtime addresses clear on stop) are treated as concrete LAN occupancy (`mapping_source: "lan"`), since Docker does not publish those on the host stack.

Traefik `Host(\`…\`)` / `Host(\`a\`, \`b\`)` / `HostSNI(\`…\`)` / `HostHeader(\`…\`)` rules (HTTP when the router entrypoint is `web`/`http` without TLS; regexp templates dropped), `caddy:` / `caddy_0` site addresses (wildcards dropped), nginx-proxy `VIRTUAL_HOST` / `LETSENCRYPT_HOST` (attached to the `VIRTUAL_PORT` mapping, default 80, falling back to 80/443/8080/8443 or lowest host port), and Unraid `net.unraid.docker.webui` (`[IP]` / `[PORT:n]` resolved to the host port when published, dropped when mappings exist and `n` is unpublished) become `urls` on the port. `traefik.enable=false` drops Traefik hosts while homepage/WUD hrefs still count (`{{hostname}}` templates dropped). Label URLs attach to the router's service port, else 80/443/8080/8443, else the lowest host port when multiple mappings exist. Host-network inode-only rows use the same web/lowest heuristic on attributed listen ports.

Containers may set `port-light.port.<n>.name` / `.category` labels (`n` = host or container port); classification merges them into the row's service name (`from_label: true`). Stopped containers still contribute `PortBindings`, which render as `configured` (amber) when nothing is listening.

## Compose

`COMPOSE_SCAN_DIR` is walked up to `COMPOSE_SCAN_DEPTH` (default 4), skipping `.git`, `node_modules`, virtualenvs, and directory names in `COMPOSE_SCAN_EXCLUDE_DIRS`, capped by `COMPOSE_SCAN_MAX_FILES`. Depth pruning happens before entering deeper directories. A missing or unreadable in-scope directory fails the source. Reaching the file cap sets `summary.compose_truncated` (Compose pill turns amber). Directories named `data` are walked unless explicitly excluded. Exclusions apply to automatic discovery only; files reached through `include` or `extends` are still read and confined within `COMPOSE_SCAN_DIR`.

Clean Compose scans are memoized in an LRU tree cache (`_TREE_CACHE`, max 16 entries) keyed on walked directory signatures, read/probed file `lstat`/`stat` metadata (`st_mode`, `st_dev`, `st_ino`, `st_size`, `st_mtime_ns`, `st_ctime_ns`, realpath), and `include` glob expansions. Incomplete or truncated scans are never cached, so broken trees always re-verify on the next refresh.

Files matching `compose*.yml|yaml` and `docker-compose*.yml|yaml` are parsed once per scan (include discovery, macvlan names, and service parsing share one memoized document). Non-UTF-8 or unreadable files raise `ComposeWouldFail` and set `summary.compose_incomplete`; an empty YAML document parses as zero services. `!reset` and `!override` tags are preserved so `extends` plus `ports: !reset` replaces parent ports instead of merging them.

`include:` paths (string, `{ path: }`, `{ path: [a.yml, b.yml] }`, or globs such as `../shared/*.yml`) are followed. A `path:` list or glob forms one included app where later files overlay earlier ones. Included files are not scanned again as standalone stacks, and `include` does not auto-merge a sibling `compose.override.yml` unless listed in `path:`. Sibling `include:` entries share `macvlan`/`ipvlan`/`external` network names. `{ path, env_file }` interpolates the included file with those env files (inherited by nested includes), and `{ project_directory }` re-roots `.env`, `env_file`, nested `include:` paths, and `extends.file`. Top-level `env_file` interpolates the file itself. Sibling `.env` lines may start with `export `; unquoted values stop at whitespace plus `#`, while quoted `#` is kept. Compose **profiles** are ignored so every service's declared ports count toward occupancy. `network_mode: service:…` and `container:…` (case-preserving) ignore declared ports because they belong to the target service; host-network leftover `ports:` / `deploy.ports` are ignored in favor of `expose:`; `network_mode: !reset` returns to default bridge.

A sibling `compose.override.yml` / `docker-compose.override.yml` merges onto its base file (`ports: !reset` / `deploy.ports: !reset` replaces; `services: !override` / `!reset` replaces the mapping; `<service>: !override` replaces that service). Override files are not scanned alone when the base exists. Multi-document YAML (`---`) merges identically. Unquoted `22:22` stays a port mapping (YAML 1.2 integers; PyYAML sexagesimal is disabled). Long-syntax `host_ip: "[::1]"` strips brackets. `published` without `target` is ignored unless `mode: host`.

Supported port syntax:

- Short: `8080:80`, `0.0.0.0:8080:80`, `127.0.0.1:8080:80`, `8080:80/tcp`, YAML `{8080: 80}` / `{53/udp: 53}` / `53/udp:53`
- Long: `{ published, target, protocol, host_ip, mode }` (`mode: host` without a usable `published` uses `target` as host port; `published` or `target` may carry `/udp`)
- Swarm `deploy.ports` (override and `extends` merge like `ports`, including child-only `deploy.ports`)
- `${VAR}`, `$VAR`, `${VAR:-default}`, `${VAR-default}`, `${VAR:+alt}`, `${VAR+alt}`, `${VAR:?err}`, `${VAR?err}` from sibling `.env` and Compose `env_file` / `include.env_file` (never Port-Light's own process environment). Defaults support `$FALLBACK` and nested `${INNER}`. Unset/empty `${VAR:?}`, missing required `env_file` (`required` defaults to true), missing `include`, or missing `extends.file` skip that project and set `summary.compose_incomplete`. `required: false` env files and the implicit sibling `.env` remain optional.
- Ranges (`3000-3002:80` → 3000, 3001, 3002), capped at 4,096 ports per mapping and 65,536 parsed/emitted mappings per scan
- `network_mode: host` (or host `ns:`) plus `expose:` — container ports count as host ports (bridge `expose` is ignored)
- Compose `macvlan`/`ipvlan` `ipv4_address` / `ipv6_address` plus `expose` and/or published `target` — concrete LAN occupancy (`mapping_source: "lan"`) on that IP (bridge static IPs are not host occupancy). Network drivers may be declared in an `include:` or `extends.file`, and `external: true` (or `{ name: … }`) networks with a static IP are treated identically when Docker is down. `extends.file` interpolates its own sibling `.env` and top-level `env_file` with caller env overlaying `.env`.

Conflict keys use `(project_dir, service_name)` where `project_dir` is relative to the scan root (`apps/wiki` vs `other/wiki`), so distinct services in the same project also conflict on overlapping binds (`name:` is display-only). Bind overlap is address-family and network-isolation aware: dual-stack wildcards (`*` / `::` / unset) overlap host binds on either family, `0.0.0.0` overlaps IPv4 host binds only (not IPv6-only binds such as `::1`), and `macvlan`/`ipvlan` concrete LAN declarations (`mapping_source: "lan"`) conflict only with overlapping concrete LAN addresses rather than host wildcards or loopback binds. Merged base + override files belong to the same stack and do not self-conflict.

## Classification

For each port in the union of listeners ∪ Docker mappings ∪ Compose ∪ manual entries:

| Status | Rule |
|--------|------|
| `used` | Listening, or a Docker publish (not bare host-network `EXPOSE`) whose container is `running` / `paused` / `restarting` |
| `configured` | Compose, manual, host-network `EXPOSE`, or a stopped Docker publish, and not `used` |
| `free` | Not in the union — synthesized in the UI during numeric search; `#/port/N` loads `GET /api/ports/{N}` |

`source_type` tags rows for filters (`docker` / `system` / `host` / `manual`). `system` vs `host` derives from the known-port category, not the OS.

Hidden ports are omitted unless `include_hidden=true` **and** the caller is authorized (open LAN, Basic Auth, or `X-Hidden-Unlock`). When hidden ports are locked, `summary.hidden` is `0`, `summary.free` excludes hidden ports, non-visible ports return uniform `404` on `/api/ports/{N}`, `/api/ports/{N}/history`, and `/api/observations/ports/{N}`, batch observations omit non-visible ports with `hidden_withheld`, and `/api/free-runs`, `/api/manual-ports*`, and `/api/hidden/*` (plus `/api/ports/suggest` and `/api/reservations` when `AGENT_TOKEN` is unset) return `403` to prevent existence-enumeration side channels.

`GET /api/free-runs` finds the largest contiguous free runs within the requested range (or `PORT_RANGE_START`–`PORT_RANGE_END`). Unconstrained automatic allocation (`GET /api/ports/suggest` and `POST /api/reservations` when both `start` and `rule` are omitted) always enforces a lower bound of `>= 1024` (returning `400` if `end` or `PORT_RANGE_END` is `< 1024`), keeping privileged ports (`1–1023`) out of automatic picks while leaving dashboard range display and explicit `start` or `rule` bounds verbatim. With `scope=all`, allocation also subtracts peer occupancy and may be gated by `AGENT_TOKEN` / `X-Agent-Token`. `GET /api/ports/{N}` never returns a free stub for a hidden port. When unlocked with a complete, current snapshot, a hide-only cell reports `status: "free"` and `is_hidden: true`, and `summary.hidden_ports` / `summary.hidden_occupancy` let numeric search preserve hidden styling without repainting a `used` port as `configured`.

Guessed access URLs: loopback binds use `127.0.0.1`; LAN-only binds use that IP; `0.0.0.0` / `::` uses `URL_HOST` or `localhost`. `URL_HOST` wins when set (except loopback). Link-local (`169.254/16`, `fe80::`) and the default Docker bridge (`172.17.0.0/16`) classify as `link`, not `lan`, and are never guessed as access hosts.

## Automation clients

`port_light_client/client.py` is the shared client module for non-browser integrations. It owns URL validation, authentication headers, TLS and timeout handling, redirect refusal, response validation, compact port rows, named capability checks, and normalized errors, with a narrow transport seam for tests. `port_light_client/cli.py` and `port_light_client/mcp.py` are thin adapters over it; neither duplicates HTTP logic or scans the host directly.

The CLI covers diagnostics, port checks, occupancy listing, rules, reservations, recovery, and MCP config generation (see the [CLI guide](cli.md)). Human output redacts release tokens; `--json` uses a versioned envelope (`schema_version: 1`) with distinct exit codes for success, valid negative results, input/state errors, and operational failures. Reservation tokens are stored by normalized server URL and port in owner-only local state (platform state directory on hosts, `/data/cli-state` in Docker so tokens survive container replacement). The server remains authoritative.

`GET /api/meta.capabilities` maps feature names to integer interface versions so clients negotiate behavior directly rather than comparing product versions. Read-only calls proceed when responses validate locally; exact reservations require the advertised `exact_reservations` and `idempotent_reservations` capabilities before mutating server state, and reject responses missing a release token per port or the actual scope.

`POST /api/reservations` with `require_count=true` makes allocation all-or-none under the store write lock: the server commits either the full requested count or nothing. If a capable server ever returned a partial batch, the CLI retains returned release tokens for recovery and reports an operational failure.

## Persistence

`POST /api/manual-ports/batch` accepts `{start, end, label}` for 1–64 contiguous ports, rechecks fresh scanner data, verifies manual claims and hidden ports under the same store lock as agent allocations, and commits atomically or returns `409`. Ordinary single-port manual entries remain annotations and may describe an occupied port.

Configuration lives in `$PORT_LIGHT_DATA_DIR/port_light.json`. Settings edits debounce and auto-save through serialized requests so older responses cannot overwrite newer drafts. Atomic file replacements create owner-only files. Only a missing file initializes empty state; read errors, invalid JSON, or malformed records raise `StoreReadError`, return `503` on affected routes, and preserve the file on disk. Store reads use a file-identity and generation cache (`st_dev`, `st_ino`, `st_mtime_ns`, `st_ctime_ns`, `st_size`, `_generation`) in `backend/port_store.py` so background scans detect hand edits without reparsing unchanged files. Agent reservations store only a SHA-256 hash of each release token. Saved peer passwords live in plaintext in `port_light.json` so the hub can authenticate to peers — protect the data volume and backups. When `HISTORY_RETENTION_DAYS` is non-zero (default 7), `backend/history.py` and `backend/agent_events.py` share one SQLite connection and lock on `history.db` for state transitions, deterministic observation events, and allocation activity. A process-wide `threading.Lock` guards `port_light.json` read-modify-write and reservation batches; run only one container per data directory.

The mounted settings controller tracks confirmed values, drafts, per-key revisions, and in-flight keys separately, sending only dirty fields and using independent queues/status lines for settings and peer writes. Patching a field with `null` deletes the saved override and restores environment/default inheritance.

`GET /api/doctor` builds structured checks and a copy-ready report string (`GET /api/doctor/report` downloads JSON) from an aggregate allowlist of booleans, counts, enum states, and sanitized recent degradation source/reason pairs. It never receives or emits host/peer names, URLs, ports, bind addresses, absolute paths, credentials, or raw environment values.

Other Port-Light instances are stored under `peers` (id, display name, optional 120-character plain-text description, origin URL, optional Basic Auth; legacy `machines` arrays remain readable on disk but are ignored). `GET /api/hosts` echoes saved peer usernames for form refill and never returns passwords.

When peers are configured (up to 32), the hub pulls `GET /api/ports` and `GET /api/health` from each origin (4-second socket timeout, no redirects, `http`/`https` only, environment proxies disabled). Before every request, each DNS answer is checked against the IP policy: private, loopback, Tailscale CGNAT (`100.64/10`), and IPv6 link-local addresses are allowed; public, IPv4 link-local, multicast, unspecified, and cloud metadata addresses are rejected. The dialer connects directly to the validated `getaddrinfo` socket addresses while preserving the original hostname for `Host`, TLS SNI, and certificate verification. `scope=all` queries up to six peers concurrently and returns `503` if any peer is unavailable, incomplete, or lacks `summary.scan_complete: true`. The browser never connects to peers directly (`connect-src 'self'`). Local actions (hide, labels, add) are not forwarded, and `X-Hidden-Unlock` is validated on the hub to gate peer hidden rows, history, and diagnostic scopes. Because a Docker bridge container often cannot route to Tailscale `100.x`, use a LAN IP or `network_mode: host` on the hub.

`PORT_LIGHT_HOST_NAME` and `PORT_LIGHT_HOST_DESCRIPTION` supply deployment defaults for this machine's title and optional 120-character note (overridable in Settings). `PORT_LIGHT_PEERS` supplies the env overlay when the data file has no `peers` key or when `PORT_LIGHT_SETTINGS_SOURCE=env` (`PUT /api/hosts` then returns `403`).

Non-secret settings resolve as **default < env < file**, unless `PORT_LIGHT_SETTINGS_SOURCE=env` (env wins, `PUT` returns `403`). `local_scanners` resolves as one atomic non-empty set consumed directly by the monitor. Paths and secrets (`COMPOSE_SCAN_DIR`, `AUTH_*`, `HIDDEN_UNLOCK_PASSWORD`) remain env-only.

## Frontend

### Routes and navigation

No framework. Hash routes:

- `#/` — occupancy grid
- `#/settings` and `#/settings/{appearance|occupancy|hosts|automation|analysis|advanced|supporter}` — Settings panels
- `#/doctor` — Setup / Doctor diagnostics
- `#/manage/{conflicts|reservations|rules}` — local port management
- `#/workspace/{key}` and `#/workspace/{key}/port/{N}` — registered local extensions (such as the troubleshooting workspace)
- `#/port/{N}` — port detail on this machine (free ports fetch `GET /api/ports/{N}`)
- `#/h/{id}` and `#/h/{id}/port/{N}` — peer machine grid and read-only port detail

`action-menu.js` controls the **Manage ports** disclosure (Conflicts, Find free ports, Reservations, Port rules, Add port, Show hidden ports), including keyboard focus and dismissal. Settings stays a separate header link; its Advanced panel links to Setup / Doctor. Skip-to-content targets `#grid`, the active host column, `#settings-form`, `#doctor-page`, or `#management-page`.

Keyboard shortcuts: `/` and `Ctrl/Cmd+K` focus `#search` (switching back from non-grid views when triggered via `Ctrl/Cmd+K`). Inside `#search`, `Enter` on a numeric port jumps straight to `#/port/{N}` on the focused host, and `ArrowDown` moves focus to the first visible matching `.port-cell` card.

### Multi-host layouts and progressive rendering

`host_layout` defaults to `waterfall`: host boards sit in an auto-fitting CSS grid capped at the number of rendered machines (so 1–2 host setups expand across desktop width) and collapse to a single column under 900px. `ResizeObserver` batches all board height reads before writing `gridRowEnd` spans so shorter boards pack cleanly without forced reflow loops. The optional `tabs` layout renders only the focused host behind a keyboard-accessible switcher. Neither fleet size nor viewport silently overrides the saved layout, and occupancy totals are never summed across hosts.

The focused host fetches first while background refreshes poll remaining hosts through a three-host worker pool (`fleet.js`), coalescing overlapping timer, SSE, and manual triggers into at most one pending round. Waterfall boards render progressively as each host finishes loading and patch per-board DOM incrementally (`grid.js`), preserving focus and avoiding unnecessary re-renders on unchanged boards. Card columns adapt to board width and selected density, and expanded Compose ranges match the parent grid's card sizing. Search, sort, range, and kind chips apply across every rendered host; search also matches host names and descriptions. `port-groups.js` groups rows by Compose declarations and falls back to Docker `compose_project` / `compose_service` container labels when no local Compose file matches.

The refresh slider exposes an advisory peer capacity derived from six peers at the default 5-second cadence, capped at the 32-peer limit (reached at 30 seconds; 1/2/5-minute choices lower polling traffic without raising the limit).

### Themes and card density

Theme selection splits into `theme_mode` (`system` / `dark` / `light`, with `system` following `prefers-color-scheme`) and `theme_palette` (the built-in default palette plus 10 named families — Gruvbox, Catppuccin, Solarized, Nord, Dracula, Tokyo Night, One Dark, Everforest, Rosé Pine, and Kanagawa — all in both dark and light modes, totaling 22 built-in themes). Attributes `data-mode` and `data-palette` on `html` select the palette; the picker and pre-paint startup script (`boot.js`) share one availability map.

Custom server-stored palettes (`<data-dir>/themes.json`, managed via `/api/custom-themes`) select as `@custom:<id>`, applying 15 inline custom properties on `html` over static `[data-palette]` blocks (falling back to built-in colors if the custom palette lacks the active brightness). The Nord, Dracula, and Tokyo Night light palettes adapt colors from [Navidrome Stat](https://github.com/StepaniaH/navidrome-stat) with adjusted tinted status colors; theme tests verify variant coverage, startup/runtime agreement, and WCAG AA contrast. An active Supporter Key lights a theme-matched metallic Harbor Beacon nameplate across all 22 built-in themes (`supporter-header.js`).

`grid_density` (`loose` / `standard` / `compact`; legacy `comfortable` maps to `standard`) writes sizing custom properties (`--cell-min-w`, `--cell-gap`, `--cell-pad-x`, `--cell-pad-t`, `--cell-pad-b`, `--cell-min-h`) on `html` while keeping text size fixed. Optional card bind-address summaries (`show_bind_addresses`, with independent `show_bind_ipv4` / `show_bind_ipv6` toggles) omit wildcard-only families (`0.0.0.0` / `::`), show one representative address per family plus `+N` for extras, and middle-elide long IPv6 addresses while keeping exact binds in tooltips and port details.

Appearance is cached in `localStorage` only to prevent pre-paint flicker before `/api/settings` loads; `state.js` is the sole writer and persists only after server load or saved changes (unsaved previews never write). Sort, grouping, range, kind chips, and `showHidden` live in `port-light-view`. UI copy lives in `frontend/locales/{en,fr,de,es,zh-CN,zh-TW,ja}.json`; `frontend/i18n.js` sets `html lang`, and re-selecting the active language skips redundant saves.

### Accessibility, focus, and hidden-port lock

`HIDDEN_UNLOCK_PASSWORD` is sent as `X-Hidden-Unlock` from `sessionStorage` (never hashed client-side). An unlock fetch aborts any in-flight occupancy poll so a locked response cannot overwrite it, and closing the modal restores focus to the trigger. Without `HIDDEN_UNLOCK_PASSWORD` or Basic Auth, hiding a port is a UI filter only. Hidden occupancy cells retain used/configured colors at reduced opacity (chrome `.hidden` uses `display: none`). Numeric search while hidden ports are locked queries `/api/ports/{N}` and keeps a locked cell until a free/404 response arrives, never painting a withheld hit as free.

The detail drawer acts as a modal (Tab trap, `aria-modal`, `inert` on surrounding chrome) only under 900px, and drops the trap on resize to desktop so Tab returns to the grid. On mobile viewports, the drawer sits above the sticky header (`top: 0`, `z-index: 45`). Close auto-focuses only when opening; background refreshes skip full rerenders when the row signature is unchanged, preserving edit focus and manual-label drafts for the active port. `.port-cell` `:focus-visible` outlines compose with conflict and selected shadows so keyboard focus remains visible on every state. Copy-on-click toasts anchor cleanly to the clicked card or beside the detail header port number. `#grid` and each `.host-grid` carry `aria-busy` while loading, and refresh/error banners remeasure the sticky header height.

### Module boundaries

The entry script loads as a native ES module (`<script type="module" src="/static/js/app.js?v=N">`):

- **Core state & utilities:** `state.js` (single mutable store `S`, appearance/view helpers), `dom.js` (element refs, header/sync helpers), `text.js` (i18n lookups and escaping), `kinds.js`, `leases.js`, `bind-addresses.js`, `a11y.js`, `modal.js`, `select.js`, `action-menu.js`, `port-groups.js`
- **Data & routing:** `api.js` (HTTP and conditional ETag fetches), `hosts.js` (catalog selectors and URL builders), `fleet.js` (scale policy and three-host refresh pool), `router.js` (hash routing)
- **Views & controllers:** `grid.js` (summary bar, progressive host boards, incremental patching), `detail.js` (drawer/modal and hide/label flows), `scan-warning.js` (scanner warning disclosures), `management.js` (Conflicts, Reservations, Port Rules), `doctor.js` (Setup / Doctor), `settings.js` (controller, drafts, and auto-save) with `settings-appearance.js`, `settings-automation.js`, `settings-peers.js`, `settings-analysis.js`, `settings-supporter.js`, and `settings-format.js`, `supporter-header.js` (Harbor Beacon nameplate), `ui-links.js`, `workspace.js`, and `extension-assets.js`
- **Orchestration:** `app.js` owns boot, polling/SSE, global shortcuts, and coordination across views

API functions return responses or data and never import views. The grid does not import the detail view; detail actions receive refresh callbacks from `app.js`. Module chunks revalidate (`Cache-Control: no-cache`) so upgrades never mix generations; `?v=` query parameters in `frontend/index.html` / imports and `CACHE_BUST` in `frontend/i18n.js` remain the release cache-busters.

## Why not Kubernetes / remote Docker

Remote `DOCKER_HOST`, Swarm, and Kubernetes need a different agent. See [project scope](../CONTRIBUTING.md#scope).

## Allocation and authentication failure boundaries

Compose ranges validate as constant-space intervals before row expansion. Each range permits at most 4,096 ports, and each scan enforces separate 65,536-row parsed and emitted budgets across files, includes, host-network `expose`, and `macvlan` copies (duplicated declarations count toward the budget). Exceeding either limit stops that work, marks the scan incomplete, and blocks free-port certification and allocation. Split overlong single ranges; narrow declarations or scan scope when the whole-scan budget is exceeded. Matching short-syntax host/container ranges map corresponding endpoints rather than repeating the first target.

`summary.compose_diagnostics` surfaces at most eight structured diagnostics with relative filenames, validated numeric ranges, and limits. It is omitted while hidden data is locked. The UI escapes all values and suppresses stale diagnostics.

Reservation `POST`s commit a hashed request receipt and claimed entries in one atomic store replacement under the allocation lock. Release tokens are HMAC-derived from the caller's secret request key and port; plaintext credentials are never written to server state. See [integrations.md](integrations.md#reservation-recovery) for retention limits.

Basic Auth is disabled only when both `AUTH_USER` and `AUTH_PASSWORD` are absent. Setting either variable without a nonempty pair returns `503` on protected routes while `/api/health` stays reachable and reports `degraded`. Credentials compare as UTF-8 bytes, including Unicode passwords and hidden-unlock credentials.

## Named port ranges

`port_rules` is an optional array in `port_light.json`, validated by `backend/port_rules.py`. Rules have a unique name, inclusive `start`/`end`, and optional Compose project identifiers (relative `project_dir` paths such as `prod/wiki` or `project_name` values). Each project entry may belong to one rule; ranges may overlap, and unassigned projects are not flagged.

Allocation resolves the selected rule before scanning its range and validates it again under the store write lock. Explicit `start`/`end` bounds must lie inside the rule, and both named rules and explicit `start` bounds are honored verbatim (omitting both `start` and `rule` enforces `>= 1024` and returns `400` if `end` or `PORT_RANGE_END` is `< 1024`). Idempotent retries replay their saved receipt even after a rule is changed or deleted, and rule edits never move or release existing reservations. Rule writes invalidate cached classified responses so range violations and ETags update immediately.

The browser stores its request key before sending a reservation `POST` and retains returned release tokens in session storage. These values never appear in list responses. Closing the tab discards browser recovery state, so permanent reservations need an exported release command or a persistent CLI client.

## Local application navigation

Applications composed with the FastAPI app can register links to their own local pages using the [UI navigation hook](ui-extensions.md). The core owns the shared toolbar, localization, and instance authentication; the composed app registers and implements its own routes.
