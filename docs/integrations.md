# Integrations

[← Documentation index](README.md)

Port-Light is read-mostly by design: external scripts, monitoring stacks, and coding agents interact with a small JSON API plus optional push channels.

All examples assume an instance at `http://127.0.0.1:2100`. When Basic Auth is enabled, add `-u user:password` (curl) or an `Authorization` header.

For a shell wrapper around diagnostics, checks, reservations, and releases, see the [command-line client guide](cli.md). The CLI and MCP server share one dependency-free HTTP client and error model.

## Connect an AI assistant

Open **Settings → Automation** and copy the setup prompt into your AI tool. The running instance serves the [installation guide](ai-setup.md) at `/ai-setup.md` and the portable skill at `/skill.md`; both follow instance Basic Auth. The guide covers host and Docker clients, updating existing configs, and read-only verification. The AI execution environment must be able to reach the instance.

## HTTP API

Core endpoints (interactive OpenAPI docs live at `/docs` on a running instance):

| Method | Path | Purpose | Auth / Gate |
|--------|------|---------|-------------|
| `GET` | `/api/ports` | Occupancy snapshot and summary (`ETag` / `If-None-Match`) | Basic Auth if enabled; hidden rows require unlock (`include_hidden=true`) |
| `GET` | `/api/ports/{port}` | Full detail row for one port (or free stub) | Basic Auth; non-visible ports return `404` when locked; `503` if incomplete |
| `GET` | `/api/ports/{port}/history` | Local state-transition history (`?hours=24`, 1–720) | Basic Auth; hidden-port gate; `404` when history is disabled |
| `GET` | `/api/ports/suggest` | Read-only free-port suggestion (`count`, `start`, `end`, `rule`, `scope`) | Basic Auth + `X-Agent-Token` (if set), or hidden-unlock gate |
| `GET` | `/api/free-runs` | Up to 10 largest contiguous free runs (`count`, `start`, `end`) | Basic Auth + hidden-unlock gate |
| `GET` | `/api/reservations` | List local manual entries and active reservations (never returns tokens) | Basic Auth; filtered by hidden-port visibility |
| `POST` | `/api/reservations` | Atomically allocate and persist reservations | Basic Auth + `X-Agent-Token` (or hidden-unlock gate) + `Idempotency-Key` |
| `GET` | `/api/reservations/request` | Read-only recovery of active claims for an `Idempotency-Key` | Basic Auth + `X-Agent-Token` (if set) + `Idempotency-Key` |
| `DELETE` | `/api/reservations/{port}` | Release one reservation | Basic Auth + `X-Reservation-Token` |
| `POST` | `/api/manual-ports/batch` | Atomically claim 1–64 contiguous manual ports (`{start, end, label}`) | Basic Auth + hidden-unlock gate |
| `GET` / `PUT` | `/api/port-rules` | Read or replace named port-range rules | Basic Auth; `PUT` returns `403` in settings read-only mode |
| `GET` | `/api/observations/ports/{port}` | Sanitized TCP/UDP evidence snapshot and recent deterministic events | Basic Auth; hidden-port gate (`include_hidden=true`) |
| `GET` | `/api/doctor` | Structured setup checks and sanitized report (`/api/doctor/report` downloads JSON) | Basic Auth |
| `GET` | `/api/events` | Server-Sent Events stream (`hello` and `refresh` hints, no port payload) | Basic Auth |
| `GET` | `/api/metrics` | Prometheus text aggregates (`METRICS_ENABLED=1` required, else `404`) | Basic Auth; omits hidden counts when locked |
| `GET` | `/api/health` | Liveness, monitor readiness, scanner states, and recent degradations | Always unauthenticated (redacts degradation scopes when locked) |

### Suggest free ports

`GET /api/ports/suggest` is read-only planning; it returns candidate free ports without saving anything (passing `reserve=true` or `ttl` returns `405`).

```bash
curl -s "http://127.0.0.1:2100/api/ports/suggest?count=2"
```

```json
{
  "ports": [1024, 1025],
  "reserved": [],
  "failed": [],
  "reservations": [],
  "expires_at": null,
  "scope": "self",
  "range": {"start": 1024, "end": 9999}
}
```

- Skips anything listening, published by Docker, declared in Compose, reserved manually, or hidden.
- When both `start` and `rule` are omitted, suggestions and reservations always enforce a lower bound of `>= 1024` so privileged ports (`1–1023`) are never selected automatically. If `end` (or `PORT_RANGE_END`) is below `1024`, the server returns `400` and requires an explicit `start` or `rule`; explicit `start` and named `rule` bounds are honored verbatim.
- `count` is capped at 64.
- `scope=all` also excludes ports occupied or hidden on configured peers. If any peer response is unavailable, stale, locked, truncated, or incomplete, the request returns `503`. A successful response reports `"scope": "all:<reachable>/<total>"`.
- A local failed, incomplete, or stale scan returns `503`. Peer summaries must explicitly report `scan_complete: true`; older peers must be upgraded before `scope=all` can allocate ports.

### Reserve ports

`POST /api/reservations` atomically allocates and persists free ports as reservations (configured / amber on every map). It accepts the same range, rule, count, and scope options as JSON, defaults to `require_count=true`, and requires an `Idempotency-Key` header.

```bash
# Generate once, retain securely, and reuse this key for retries of this request.
export PORT_LIGHT_REQUEST_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
curl -s -X POST "http://127.0.0.1:2100/api/reservations" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: $PORT_LIGHT_REQUEST_KEY" \
  -d '{"count":2,"label":"preview","ttl":3600}'
```

```json
{
  "ports": [1024, 1025],
  "reserved": [1024, 1025],
  "failed": [],
  "reservations": [
    {"port": 1024, "token": "<save-this-token>", "expires_at": 1764205200},
    {"port": 1025, "token": "<save-this-token>", "expires_at": 1764205200}
  ],
  "expires_at": 1764205200,
  "scope": "self",
  "range": {"start": 1024, "end": 9999}
}
```

- Save each returned `token`: the server stores only its hash and can reconstruct it only when you retry or recover with the same `Idempotency-Key`. Release a reserved port with `DELETE /api/reservations/{port}` and `X-Reservation-Token: <token>`. Manual entries use the manual-port API.
- `ttl` (60–604800 seconds) creates expiring leases that disappear automatically once expired; omit `ttl` (or set `null`) for a permanent reservation (`"expires_at": null`).
- `require_count=true` (the default on `POST /api/reservations`, and always used by the CLI) makes allocation all-or-none: if fewer than `count` ports fit, nothing is reserved.
- When both `start` and `rule` are omitted, reservations always enforce a lower bound of `>= 1024` (returning `400` if `end` or `PORT_RANGE_END` is `< 1024`); explicit `start` or a named `rule` uses the requested lower bound verbatim.
- `scope` controls which hosts are checked. Even with `scope=all`, reservations are saved only on the instance receiving the request; peer data is used as an observation, so independent hubs can select the same port.
- Allocation coordinates this Port-Light process only. It does not bind OS sockets; another process can still claim a port after a scan.

### Reservation recovery

`Idempotency-Key` must contain 43–128 URL-safe characters (`[A-Za-z0-9_-]`); generate it randomly and protect it like a release token. Replaying `POST /api/reservations` with the same key and identical parameters returns the original active claim without rescanning. While a receipt is retained, different parameters or a partially/fully inactive claim return `409` and never reallocate.

`GET /api/reservations/request` with that `Idempotency-Key` recovers still-active claims without creating anything (`503` if the original `POST` is still in progress, `404` if absent, `409` if all original ports are inactive). For a partially released batch, it returns the active subset and `inactive_ports`. Both endpoints enforce Basic Auth and any configured `AGENT_TOKEN`. Neither recovery nor retries extend the original TTL.

Active receipts are retained for the reservation lifetime and are never evicted; the ledger rejects new reservations only when all 4,096 entries are active. Inactive receipts are retained for up to seven days or until evicted oldest-first at the 4,096-entry capacity. Never resubmit an old key via `POST` after that window — use read-only `GET /api/reservations/request` when uncertain.

### Scanner selection and peer compatibility

`PORT_LIGHT_SCANNERS` defaults to `listen,docker,compose`. Every enabled source must complete successfully before Port-Light confirms free ports. A source that finishes with zero rows is `ok`; a source that cannot be read is `failed`. Omitting a source marks it `disabled` and excludes its occupancy from checks. At least one source must remain enabled.

The same selection can be updated atomically under **Settings → Machines & scanning** or via `PUT /api/settings` with `local_scanners: ["listen", "docker"]`. Saved values override environment defaults unless settings are locked to the environment (`PORT_LIGHT_SETTINGS_SOURCE=env` or `SETTINGS_READONLY=1`). Changes apply to subsequent scans without restarting the container.

For a host with listeners and Compose files but no Docker:

```yaml
environment:
  PORT_LIGHT_SCANNERS: listen,compose
```

Use `listen` when only host listeners are in scope, or `listen,docker` when Compose files on disk are intentionally excluded. Fix a temporary failure of a required source rather than disabling it.

For `scope=all`, every configured peer must return `summary.scan_complete: true` and pass freshness and visibility checks. A legacy peer without that field remains viewable on the dashboard, but causes cross-host allocation to return `503` without reserving anything. `scope=self` does not consult peers. Upgrade peers to a release supporting `summary.scan_complete` before enabling `scope=all`.

### Agent token

Set `AGENT_TOKEN` to require an `X-Agent-Token` header on `GET /api/ports/suggest`, `POST /api/reservations`, and `GET /api/reservations/request`. Basic Auth continues to apply alongside it. When `HIDDEN_UNLOCK_PASSWORD` is configured without Basic Auth, CLI and MCP suggestions/reservations require `AGENT_TOKEN` (`PORT_LIGHT_AGENT_TOKEN`), while single-port `check` on unhidden free ports requires Basic Auth (`PORT_LIGHT_AUTH`); explicitly hidden ports stay `404` unless unlocked.

### Largest contiguous runs

```bash
curl -s "http://127.0.0.1:2100/api/free-runs?count=8&start=3000&end=4000"
```

Returns up to ten `{start, end, size}` runs with at least `count` ports, largest first, using the same completeness and freshness checks as suggestions. Claim an exact contiguous run in one transaction:

```bash
curl -s -X POST http://127.0.0.1:2100/api/manual-ports/batch \
  -H 'Content-Type: application/json' \
  -d '{"start":3000,"end":3007,"label":"Preview services"}'
```

A successful response returns `{"status":"ok","ports":[3000,3001,3002,3003,3004,3005,3006,3007]}`. Ranges must contain 1–64 ports. If any port in the range is occupied, reserved, or hidden on recheck, the response is `409` and nothing is added. Storage failures return `500` for writes or `503` for unreadable/invalid data. Entries created this way use standard manual-port editing and deletion; the `AGENT_TOKEN` gate applies only to suggestions and reservation creation/recovery.

### Check one port

```bash
curl -s "http://127.0.0.1:2100/api/ports/5432"
```

Returns the full row (status, source type, containers, Compose configs, guessed URLs). If occupancy cannot be confirmed and no occupied/configured row is known, the response is `503`. Hidden rows are withheld (`404`) unless `include_hidden=true` accompanies valid `X-Hidden-Unlock` or Basic Auth authorization.

### Read a port observation

```bash
curl -s "http://127.0.0.1:2100/api/observations/ports/5432?protocol=all"
```

This is the privacy-preserving evidence view for a single port. It returns one captured local snapshot with a `capture_id`, scan quality, separate `tcp` and `udp` entries, broad bind categories, local state history, and recent deterministic changes. It excludes service names, container names, file paths, URLs, raw IP addresses, process details, and manual labels. Consumers must keep `evidence_refs` with any explanation they produce.

`protocol` accepts `tcp`, `udp`, or `all`; `all` never merges TCP and UDP into one occupancy claim. Incomplete or stale scans still return known facts and flag the limitation without claiming unobserved protocols are free. `history.resolution` is `port_state_only`, so history entries cannot establish a past owner, protocol, or bind scope. When history is enabled, recent deterministic `events` share the local SQLite retention window so saved reports retain evidence across restarts.

Hidden ports return `404` unless `include_hidden=true` accompanies the same hidden-unlock authorization used by `/api/ports/{port}`. Callers that cannot see a hidden port cannot receive its observation events. Authorized hidden responses include `requires_hidden_access: true`, which report stores enforce on later reads.

### Poll efficiently

`GET /api/ports` returns a strong `ETag`; repeat polls send `If-None-Match` and receive `304` while nothing changed. Requests read the latest completed background snapshot without blocking on an active scan. Snapshots older than two scan intervals (at least 4 seconds) carry `summary.stale: true`. `summary.sources` reports `ok`, `failed`, or `disabled` for each scanner. Check `summary.scan_complete === true` before treating a missing row as free; otherwise `summary.free` is `null` and unconfirmed rows report `status: "unknown"`. Disabled sources are excluded from this check.

## Server-sent events

`GET /api/events` streams SSE frames. A `hello` event arrives on connect; `refresh` fires whenever the monitor publishes changed occupancy or stored state (listeners, Docker, Compose, or local writes). Treat `refresh` as a hint to fetch `/api/ports` with your own authorization. Keep periodic ETag polling for reconnects and peer maps:

```text
retry: 3000

event: hello
data: {}

event: refresh
data: {}
```

## Prometheus metrics

Start Port-Light with `METRICS_ENABLED=1`, then scrape:

```yaml
scrape_configs:
  - job_name: port-light
    static_configs:
      - targets: ["nas.lan:2100"]
    metrics_path: /api/metrics
```

Exported series: `port_light_ports{status="used|configured|free"}`, `port_light_hidden`, `port_light_degradations`, `port_light_compose_files`, `port_light_compose_incomplete`, `port_light_up`, and `port_light_ready`. `port_light_ready` is `1` only for a complete, current snapshot; otherwise `port_light_ports{status="free"}` is `NaN` while occupied counts may reflect retained observations. Before the first snapshot completes, `/api/metrics` returns `503`. Only aggregates are exported — never port numbers or service names.

## Webhooks

With `WEBHOOK_URL` set and `WEBHOOK_EVENTS=new_listener,conflict`, Port-Light sends a fire-and-forget JSON `POST` per event:

```json
{"event": "new_listener", "port": 6379}
```

Delivery uses a 3-second timeout, no retries, and disables redirects and environment proxies; failures are recorded as degradations on `/api/health`. Ports that stop listening or clear a conflict re-arm for future transitions, with an optional per-port cooldown via `WEBHOOK_COOLDOWN_S` (default `0`). `WEBHOOK_SECRET` adds an `X-Port-Light-Secret` header.

See the [configuration reference](configuration.md) for all environment variables.

## Coding agents

### Agent skill

`skills/port-light/SKILL.md` packages the check/suggest/reserve/release workflow for skill-capable coding agents (Claude Code, Codex, and compatible tools). Copy or link it into the agent's skills directory; the published Docker image includes it at `/app/skills/port-light/SKILL.md`, and running instances serve it at `/skill.md`.

### MCP server

`port_light_client/mcp.py` is a dependency-free MCP stdio adapter over the shared HTTP client used by the CLI. It exposes nine tools: `doctor`, `suggest_ports`, `reserve_ports`, `check_port`, `list_occupancy`, `list_rules`, `port_history`, `list_degradations`, and `release_port`.

The `port-light-cli` package installs both `port-light` and `port-light-mcp` (Python 3.11+, zero runtime dependencies; `port-light-mcp` requires v0.8.4+). In GUI clients, point to the absolute executable path and set `PORT_LIGHT_URL` to the instance reachable from the agent's machine. Generate client configuration with `port-light mcp-config --client <codex|claude-code|cursor|vscode|gemini-cli>`, and verify the adapter, diagnostics, and read-only agent gate without reserving ports via `port-light verify`. See the [AI setup guide](ai-setup.md) for client-specific registration.

Protocol behavior:

- Supports MCP protocol versions `2024-11-05`, `2025-06-18`, and `2025-11-25` (unsupported requested versions negotiate `2025-11-25`).
- Requires `initialize` followed by `notifications/initialized` before tool calls.
- Accepts newline-delimited UTF-8 JSON up to 1 MiB per message; malformed lines return a protocol error without terminating the session, and notifications never invoke tools.

Recommended tool flow:

- `doctor`: read-only connection and scan diagnostics.
- `suggest_ports`: read-only planning (without `reserve` or `ttl`).
- `reserve_ports`: all-or-none reservation with a 1-hour default lease, persistent retry recovery, and privately saved tokens omitted from tool output.
- `release_port`: releases a port using the saved token for that URL (an explicit token remains supported for claims created elsewhere).

Keep `PORT_LIGHT_URL` and `PORT_LIGHT_STATE_DIR` consistent across retries, releases, and upgrades. `reserve_ports` accepts `count`, `start`, `end`, `rule`, `scope`, `label`, and `ttl` (60–604800 seconds). Retry a failed pending call with identical arguments; once completed, a subsequent call creates a new reservation. Use the CLI's `requests` and `recover` commands for explicit recovery. If a remote release succeeds but local token cleanup fails, the result includes `remote_released: true` and a warning.

Legacy `suggest_ports(reserve=true, ...)` also defaults `ttl` to `3600` seconds, saves release tokens privately, and omits plaintext tokens from tool output. Use explicit `ttl` (60–604800 seconds) in MCP, or `port-light reserve --no-expiry` in the CLI when permanent reservations are required.

Direct host registration (using the installed `port-light-mcp` executable):

```json
{
  "mcpServers": {
    "port-light": {
      "command": "/absolute/path/to/port-light-mcp",
      "env": {"PORT_LIGHT_URL": "http://127.0.0.1:2100"}
    }
  }
}
```

Docker registration (uses `/usr/local/bin/port-light-mcp` inside the published image; `/app/mcp/server.py` also remains supported as a compatibility entrypoint, as does `python mcp/server.py` in a source checkout):

```json
{
  "mcpServers": {
    "port-light": {
      "command": "docker",
      "args": ["exec", "-i", "-e", "PORT_LIGHT_URL", "port-light", "/usr/local/bin/port-light-mcp"],
      "env": {"PORT_LIGHT_URL": "http://127.0.0.1:2100"}
    }
  }
}
```

For `docker exec`, add `"-e", "PORT_LIGHT_AUTH"` and/or `"-e", "PORT_LIGHT_AGENT_TOKEN"` before the container name when supplying credentials via `env` (`env` alone does not forward host variables into `docker exec`). This route requires access to the Docker daemon running Port-Light.

Point `PORT_LIGHT_URL` at any reachable instance or peer. Add `PORT_LIGHT_AUTH=user:password` when Basic Auth is enabled, and `PORT_LIGHT_AGENT_TOKEN=<token>` when `AGENT_TOKEN` is set (also required for MCP suggestions/reservations if `HIDDEN_UNLOCK_PASSWORD` is set without Basic Auth). `PORT_LIGHT_TIMEOUT` and `PORT_LIGHT_CA_FILE` apply to the shared MCP/CLI HTTP client.

## Port rules

`GET /api/port-rules` returns the local rule document; `PUT /api/port-rules` replaces it (enforcing Basic Auth and settings read-only mode).

```json
{
  "rules": [
    {"name": "development", "start": 20000, "end": 29999, "projects": ["wiki"]},
    {"name": "infrastructure", "start": 10000, "end": 19999, "projects": []}
  ]
}
```

`GET /api/ports/suggest?rule=development&count=2` selects that rule's range; `POST /api/reservations` accepts an optional `rule` field with the same semantics and requires a retained `Idempotency-Key`. Explicit `start`/`end` bounds may narrow the rule's range. Unknown rules or bounds outside the rule return `400`; malformed rule documents return `422`.

MCP `list_rules` lists configured rules, and `reserve_ports` / `suggest_ports` accept `rule`. Rule `projects` entries match relative Compose `project_dir` paths (such as `prod/wiki`) first and fall back to `project_name`. `/api/meta` advertises `port_rules: 1`. Rules live in the data directory; editing or deleting a rule leaves active reservations and recovery receipts intact.

`GET /api/reservations` lists local manual entries and reservations with public labels, machine names, optional expiry, and `is_reservation`. Hidden-port authorization filters this list; request keys and release tokens are never returned. Token-based release uses `DELETE /api/reservations/{port}`.
