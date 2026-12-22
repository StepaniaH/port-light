# Command-line client

[← Documentation index](README.md)

`port-light` is an HTTP client for a running Port-Light instance. It never inspects local sockets, Docker, or Compose files itself, and reservations do not bind operating-system sockets — the server remains the source of truth for occupancy.

## Install

Requires Python 3.11+. Install from a checkout, a tagged Git URL, or the `py3-none-any` wheel attached to each GitHub Release:

```bash
pipx install .
pipx install "git+https://github.com/StepaniaH/port-light.git@vX.Y.Z"

# Equivalent with uv:
uv tool install .
uv tool install "git+https://github.com/StepaniaH/port-light.git@vX.Y.Z"
```

The published Docker image bundles `port-light`, so you can run it without a host install:

```bash
docker exec port-light port-light doctor
```

Inside the container, the default `http://127.0.0.1:2100` reaches the local server, and mounting `/data` preserves reservation tokens under `/data/cli-state` across recreations. From the host, point `--url` or `PORT_LIGHT_URL` at the published port or reverse-proxy URL.

Since v0.8.4, the package also installs the `port-light-mcp` stdio server for AI tools (see the [AI setup guide](ai-setup.md)). Keep the client matched to the server release.

## Configure

Command options override environment variables.

| Setting | Environment variable | Default |
|---------|----------------------|---------|
| Server URL | `PORT_LIGHT_URL` | `http://127.0.0.1:2100` |
| HTTP Basic Auth | `PORT_LIGHT_AUTH=user:password` | unset |
| Suggestion and reservation API token | `PORT_LIGHT_AGENT_TOKEN` | `AGENT_TOKEN`, then unset |
| Reservation scope | `PORT_LIGHT_SCOPE=self|all` | `self` |
| Request timeout | `PORT_LIGHT_TIMEOUT` | `5` seconds |
| HTTPS CA bundle | `PORT_LIGHT_CA_FILE` | system trust store |
| Local token and recovery directory | `PORT_LIGHT_STATE_DIR` | platform state directory; `/data/cli-state` in the image |
| Stateless request key | `PORT_LIGHT_REQUEST_KEY` | required with `--no-save` |
| One release token | `PORT_LIGHT_RESERVATION_TOKEN` | saved token |

Three separate secrets may apply:

- `PORT_LIGHT_AUTH`: HTTP Basic Auth for the whole UI and API.
- `PORT_LIGHT_AGENT_TOKEN`: server-side gate for suggestions and reservations. When `HIDDEN_UNLOCK_PASSWORD` is set without Basic Auth, pair the instance with `AGENT_TOKEN` for `verify` and `reserve`, or enable Basic Auth for `check` on unhidden free ports (explicitly hidden ports stay hidden until unlocked).
- Reservation token: per-port secret returned on reservation and required for `release`.

Secrets are never accepted as CLI flags because process lists and shell history can expose them.

```bash
export PORT_LIGHT_URL=https://ports.example.lan
export PORT_LIGHT_AUTH='operator:password'
export PORT_LIGHT_AGENT_TOKEN='agent-token'

port-light doctor
port-light check 5432
port-light list --start 8000 --end 8999
port-light rules
port-light reserve --count 2 --start 8000 --end 8999 --label preview
port-light release 8000
```

## Commands

### `mcp-config --client codex|claude-code|cursor|vscode|gemini-cli`

Prints the TOML or JSON snippet for the selected AI client without modifying files or contacting the server. Run it from the permanent client environment: output includes the absolute executable path, target URL, persistent state directory, and secret-variable references where supported (`codex`, `claude-code`), never secret values. Merge only the Port-Light entry into your existing configuration. See the [AI setup guide](ai-setup.md) for file paths.

```bash
port-light --url https://ports.example.lan mcp-config --client codex
port-light --url https://ports.example.lan mcp-config --client claude-code
port-light --url https://ports.example.lan mcp-config --client cursor
port-light --url https://ports.example.lan mcp-config --client vscode
port-light --url https://ports.example.lan mcp-config --client gemini-cli
```

### `verify`

Launches the local MCP adapter and checks initialization, tool discovery, server diagnostics, the read-only suggestion endpoint (including its `AGENT_TOKEN` gate), and state-directory writability without reserving ports or changing AI configs (the read-only suggestion may appear in activity history). Requires v0.8.4+.

```bash
port-light verify
port-light verify --json
```

Output reports the target URL, client and server versions, individual checks, and `ai_registration: "not_checked"`. Exit `0` means all checks passed; exit `1` means at least one check failed (including credentials); startup or config errors follow the standard exit codes below. Reload the AI tool and run MCP `doctor` to verify registration there.

### `doctor`

Checks whether the server currently holds a complete, trustworthy occupancy snapshot. Exits `0` when healthy and `1` when attention is needed.

```bash
port-light doctor
port-light doctor --json
```

### `check PORT`

Inspects one port and exits `0` only when it is free (`1` if used or configured), making it suitable for CI and shell guards.

```bash
port-light check 8080
```

### `list`

Lists occupied and configured ports in `--start`..`--end` (default `1`..`9999`), with optional `--status used|configured|unknown` and `--conflicts` filters.

```bash
port-light list --start 8000 --end 8999
port-light list --conflicts --json
```

### `rules`

Lists named port allocation rules configured on the target instance.

```bash
port-light rules
port-light rules --json
```

### `reserve`

Atomically selects and reserves free ports. Defaults to `--count 1`, a 1-hour lease, and `--scope self`.

```bash
port-light reserve
port-light reserve --count 3 --start 30000 --end 39999 --ttl 30m
port-light reserve --scope all --label 'integration test'
port-light reserve --no-expiry
```

- **Default unprivileged floor (`>= 1024`)**: When `--start` and `--rule` are both omitted, the server defaults the allocation lower bound to `>= 1024` so privileged ports (`1–1023`) are skipped automatically. Passing `--end` below `1024` (or when `PORT_RANGE_END < 1024`) without `--start` or `--rule` returns an error asking for an explicit `--start` or `--rule`. Explicit `--start` and `--rule` bounds are honored verbatim.
- **Lease duration & labels**: `--ttl` accepts seconds or `s`/`m`/`h`/`d` suffixes from 60 seconds through 7 days; permanent claims require `--no-expiry`. Labels appear on the dashboard and API — do not put secrets in them.
- **Scope**: `scope=self` checks only the target server; `scope=all` also requires a complete occupancy map from every configured peer (failing closed if any peer is unavailable) and saves the claim on the target server. The CLI warns when peers exist and `--scope` was left at its default. Point shared automation at one hub URL so reservations share a single store.
- **Token storage**: Release tokens are saved privately by normalized server URL and port under `$XDG_STATE_HOME/port-light/reservations` or `~/.local/state/port-light/reservations` (override with `PORT_LIGHT_STATE_DIR`) using owner-only directories and atomic writes, and are omitted from human output.
- **Stateless mode**: Combine `--json --no-save` with a retained `PORT_LIGHT_REQUEST_KEY` and capture the returned tokens in a secret store (keep reservation JSON out of public logs):

```bash
# Generate once and retain securely; reuse after a timeout.
export PORT_LIGHT_REQUEST_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
port-light reserve --json --no-save --ttl 10m
```

If the server commits the reservation but local token storage fails, the CLI exits `3` and emits recovery JSON containing the tokens.

### `release PORT`

Releases a reservation using, in order, `--token-stdin`, `PORT_LIGHT_RESERVATION_TOKEN`, or the saved token for that server and port, then deletes the local token record. If the remote release succeeds but local cleanup fails, JSON output includes `remote_released: true` and the command exits `3`.

```bash
port-light release 8000
printf '%s\n' "$TOKEN" | port-light release 8000 --token-stdin
```

## Output and exit status

Human-readable output is the default. `--json` (before or after the command) emits one `schema_version: 1` JSON object for both successes and errors; `--help` and `--version` stay plain text.

| Exit | Meaning |
|------|---------|
| `0` | Success (for `check`, the port is free) |
| `1` | Valid negative result (occupied, unhealthy, or no capacity) |
| `2` | Invalid input or local state error before completion |
| `3` | Auth, compatibility, network, TLS, or server failure; or post-mutation local storage/cleanup failure |

HTTPS uses the system trust store unless `--ca-file` / `PORT_LIGHT_CA_FILE` sets a private CA bundle. Environment HTTP proxies, HTTP redirects, and URLs with embedded credentials, query strings, or fragments are rejected.

The client negotiates capabilities via `/api/meta`: read-only commands validate responses from older servers, while reservations require the advertised all-or-none and idempotent reservation capabilities. Errors distinguish `authentication_misconfigured` (repair `AUTH_USER` / `AUTH_PASSWORD`), `occupancy_unavailable` (check scan warnings or run `doctor`), and `upgrade_required` / `unsupported_server` (upgrade the client/server pair).

Run `port-light --help` or `port-light COMMAND --help` for the full option list.

## Retrying reservations

Normal reservations write a private pending journal under `<state-dir>/requests` before `POST /api/reservations` and remove it only after all release tokens are saved (MCP mutating `suggest_ports` / `reserve_ports` calls share this mechanism). After a timeout or token-save error, retry the identical command against the same URL and state directory to recover the original ports and tokens. Concurrent identical commands on the same state directory are guarded by a nonblocking file lock.

In `--no-save --json` mode there is no local journal: retain a random URL-safe `PORT_LIGHT_REQUEST_KEY` (43–128 characters, e.g. `secrets.token_urlsafe(32)`), reuse it on retries, and rotate it only for a new claim.

Pending files older than 7 days refuse automatic resubmission because inactive server receipts expire after 7 days (or oldest-first at the 4,096-entry ledger limit; active receipts are never evicted). Use explicit recovery commands instead:

```bash
port-light --url http://localhost:2100 requests
port-light --url http://localhost:2100 recover <request-id>
port-light --url http://localhost:2100 requests --discard <request-id>
# All three commands also accept --json.
```

- `requests` reads local state only, filters by normalized server URL, and prints request IDs, timestamps, and parameters without secrets.
- `recover <request-id>` locks the journal, checks server recovery capability, and sends read-only `GET /api/reservations/request` (never creating claims or extending leases). It saves all active tokens and removes the pending file on success, returns remaining active ports plus `inactive_ports` for partial releases, and reports conflict without allocating if wholly inactive. Deterministic rejections during `reserve` and `not_found` during `recover` clean up uncommitted pending files automatically; network, validation, or storage errors keep the file intact.
- `requests --discard <request-id>` deletes only the local pending journal without contacting the server and never releases a committed server claim — always run `recover` first.

Keep the same URL and state directory when recovering. Older journals lacking metadata attach it on one retry of the original command (stopping before `POST` and printing the request ID). Losing both the state directory and returned credentials forfeits recovery access.

## Select a port rule

On servers running v0.8.3+, allocate inside a named rule created under **Manage ports → Port rules**:

```bash
port-light reserve --rule development --count 2 --ttl 3600 --label wiki-test
```

Optional `--start` and `--end` bounds must lie inside the rule. The rule name is recorded in the pending journal so retry and recovery preserve the original parameters, and editing or deleting a rule leaves active reservations untouched. See [port management](port-management.md) for browser behavior and project assignments.
