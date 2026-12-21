# Command-line client

[← Documentation index](README.md)

`port-light` is an HTTP client for a running Port-Light instance. It does
not inspect local sockets, Docker, or Compose files itself, and a reservation
does not bind an operating-system socket. The server remains the source of
truth for occupancy.

## Install

Python 3.11 or newer is required. From a checkout or a tagged Git URL:

```bash
pipx install .
pipx install "git+https://github.com/StepaniaH/port-light.git@vX.Y.Z"
```

The equivalent `uv` commands are:

```bash
uv tool install .
uv tool install "git+https://github.com/StepaniaH/port-light.git@vX.Y.Z"
```

Each tagged GitHub Release also attaches a matching `py3-none-any` wheel for
offline or pinned installation.

The published container also includes the command, so no host installation is
needed when Port-Light is already running in Docker:

```bash
docker exec port-light port-light doctor
```

When the standard `/data` volume is mounted, container-side reservation tokens
are kept under `/data/cli-state` and survive container recreation.

Use the server URL that is reachable from where the command runs. Inside the
Port-Light container the default `http://127.0.0.1:2100` is normally correct;
from the host, use its published port or reverse-proxy URL.

The package also includes the `port-light-mcp` stdio entry point for AI tools
since v0.8.4. See the [AI setup guide](ai-setup.md). Older releases
include only the CLI; match the client to the server and check available
entry points before registering MCP.

## Configure

Command options take precedence over environment variables.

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

`PORT_LIGHT_AUTH` authenticates the whole UI/API when the server has Basic
Auth enabled. `PORT_LIGHT_AGENT_TOKEN` is a separate server-side gate for port
suggestions and reservations. When `HIDDEN_UNLOCK_PASSWORD` is set without Basic
Auth, pair the instance with `AGENT_TOKEN` (`PORT_LIGHT_AGENT_TOKEN`) for
`verify` and `reserve`, or enable Basic Auth (`PORT_LIGHT_AUTH`) for CLI
`check` access on unhidden free ports (explicitly hidden ports remain hidden
until unlocked). A reservation token is a third secret
returned for a particular port and required to release it. Credentials are not
accepted as command-line arguments because process lists and shell history can
expose them.

Examples:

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

Prints the selected client's TOML or JSON without changing AI settings or making
network requests. Use the installed CLI in its permanent environment. Output
contains an absolute executable path, the target URL, a persistent state directory,
and secret variable references where supported (`codex`, `claude-code`), never
credential values. Merge only the Port-Light
entry into the existing configuration; preserve its scope, custom settings and state.
See the [AI setup guide](ai-setup.md) for file locations and safe updates.

```bash
port-light --url https://ports.example.lan mcp-config --client codex
port-light --url https://ports.example.lan mcp-config --client claude-code
port-light --url https://ports.example.lan mcp-config --client cursor
port-light --url https://ports.example.lan mcp-config --client vscode
port-light --url https://ports.example.lan mcp-config --client gemini-cli
```

### `verify`

Starts the actual local MCP adapter and checks initialization, tool discovery,
instance diagnostics, the read-only suggestion endpoint (including its agent-token
gate), and the local state directory's writability. It does not reserve a port or
change AI configuration. A read-only suggestion can appear in activity history.

```bash
port-light verify
port-light verify --json
```

Results include the target URL, both versions, individual checks and
`ai_registration: "not_checked"`. Exit `0` means these local checks passed;
exit `1` means at least one completed check needs attention (including credentials).
Startup/configuration errors use the normal error envelope and exit codes.
Reload the AI tool and call `doctor` there to confirm that it loaded the connection.
These commands require v0.8.4 or later; check `--help` on older installations.

### `doctor`

Checks whether the server currently has a complete, trustworthy occupancy
snapshot. Exit status `0` means healthy and `1` means the diagnostic needs
attention.

```bash
port-light doctor
port-light doctor --json
```

### `check PORT`

Checks one port. It exits `0` only when the port is reported as free, which
makes it useful as a CI or shell assertion. Used or configured ports exit `1`.

```bash
port-light check 8080
```

### `list`

Lists occupied and configured ports within `--start`..`--end` (default `1`..`9999`),
with optional `--status used|configured|unknown` and `--conflicts` filters.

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

Atomically selects and reserves the requested number of free ports. The
default is one port, a one-hour lease, and `scope=self`.

```bash
port-light reserve
port-light reserve --count 3 --start 30000 --end 39999 --ttl 30m
port-light reserve --scope all --label 'integration test'
port-light reserve --no-expiry
```

Durations accept seconds or `s`, `m`, `h`, and `d` suffixes, from 60 seconds
through 7 days. Persistent reservations require the explicit `--no-expiry`
flag. Labels are visible to users of the Port-Light dashboard and API; do not
put secrets in them.

`scope=self` checks the selected server. `scope=all` also asks that server to
check every configured peer, then saves the reservation on the selected server.
It fails closed if a peer cannot provide a complete occupancy map. If peers are
configured and the scope was left at its default, the CLI prints a warning.
For shared automation, configure every caller with the same hub URL; otherwise
each Port-Light instance owns an independent reservation set.

By default, release tokens are saved locally and are not printed in human
output. On Unix-like systems they live under
`$XDG_STATE_HOME/port-light/reservations` or
`~/.local/state/port-light/reservations`; set `PORT_LIGHT_STATE_DIR` to choose
another directory. Directories are owner-only and token files are written
atomically with owner-only permissions where the platform supports them.
Tokens are partitioned by server URL and port.

For stateless automation, use JSON output together with `--no-save` and capture
the returned token in a secret store:

```bash
# Generate once and retain securely; reuse after a timeout.
export PORT_LIGHT_REQUEST_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
port-light reserve --json --no-save --ttl 10m
```

`--no-save` requires both `--json` and a retained `PORT_LIGHT_REQUEST_KEY`.
JSON reservation output contains secrets and should not be written to public
logs. If the remote reservation succeeds but local token storage fails, the
CLI returns exit `3` and emits recovery JSON containing the tokens.

### `release PORT`

Releases a reservation using, in order, a token read from standard input, the
`PORT_LIGHT_RESERVATION_TOKEN` environment variable, or the locally saved
token for that server and port. A successful release removes the local record.
If the remote release succeeds but that cleanup fails, JSON output sets
`remote_released: true` and the command exits `3`, so automation can distinguish
the completed remote mutation from the stale local token.

```bash
port-light release 8000
printf '%s\n' "$TOKEN" | port-light release 8000 --token-stdin
```

## Output and exit status

Human-readable output is the default. `--json` emits one JSON object for both
successful commands and failures, including invalid arguments; its top-level
`schema_version` is currently `1`. `--help` and `--version` remain ordinary
terminal text. The flag may appear before or after the command.

| Exit | Meaning |
|------|---------|
| `0` | The command succeeded; for `check`, the port is free |
| `1` | A valid negative result, such as occupied, unhealthy, or no capacity |
| `2` | Invalid input, or failure to read/write local state before completion |
| `3` | Authentication, compatibility, network, TLS or server failure; cleanup/storage failure after a completed reservation or release |

The client verifies HTTPS with the system trust store unless `--ca-file` or
`PORT_LIGHT_CA_FILE` selects a private CA bundle, and ignores environment HTTP
proxies so local/LAN requests are not routed externally. URLs containing credentials,
query strings, or fragments are rejected, as are HTTP redirects. The CLI
negotiates named capabilities through `/api/meta`. Read-only checks can validate
responses from older servers, but reservation commands require the advertised
all-or-none allocation and idempotent reservation capabilities before changing server state. Install the CLI
and server from the same release when reservation support is required.

Run `port-light --help` or `port-light COMMAND --help` for the complete option
reference.

## Retrying reservations

For normal CLI reservations, a private pending request is saved under
`<state-dir>/requests` before HTTP mutation. Retry the identical command against
the same URL and state directory after a timeout or token-save failure: it
recovers the same ports and release tokens. The pending file is removed only
when all returned tokens are saved. A later successful command is a new request.
Identical concurrent commands sharing that state directory are serialized by a
nonblocking file lock; the second reports an in-progress error. MCP uses the
same persistent state mechanism for mutating `suggest_ports` calls.

With `--no-save --json`, set `PORT_LIGHT_REQUEST_KEY` to a securely retained,
random URL-safe secret of 43–128 characters (for example `secrets.token_urlsafe(32)`).
Reuse it after errors; choose a new key only for a deliberately new reservation.
There is no local recovery journal in this mode.

Pending files older than seven days refuse automatic resubmission because the
server may have retired an inactive receipt (inactive receipts are retained up
to seven days or until evicted oldest-first at the 4,096-entry ledger limit;
active receipts are never evicted). Use the explicit recovery commands:

```bash
port-light --url http://localhost:2100 requests
port-light --url http://localhost:2100 recover <request-id>
port-light --url http://localhost:2100 requests --discard <request-id>
# All three commands also accept --json.
```

`requests` reads local state only, filters by normalized server URL, and lists
request IDs, timestamps and parameters without printing secret keys. `recover`
locks the selected journal, checks the server's recovery capability, and performs
GET `/api/reservations/request`. It never creates a new claim or extends a lease.
After validating the response and saving every active release token, it removes
the pending file. Network, validation, or token-storage failures preserve it.
A batch with some ports already released returns the remaining active ports and
`inactive_ports`; a wholly inactive request reports conflict without allocating.
Deterministic server rejections during `reserve` and `not_found` responses during
`recover` remove the uncommitted pending file so future requests with the same
parameters are not blocked.

Always run `recover <request-id>` before considering `requests --discard <request-id>`:
`--discard` deletes only the local pending journal without contacting the server
and will **not** release a reservation that already committed on the server.

Keep the same URL and state directory when recovering. Older journals without
metadata need one retry of the original command to attach that metadata without
changing the secret key. An old request then stops before POST and prints its ID.
Losing the state folder and the returned credentials also loses recovery access.

CLI/MCP errors now distinguish `authentication_misconfigured` (repair AUTH_USER /
AUTH_PASSWORD), `occupancy_unavailable` (inspect the scan warning or run Doctor),
and `upgrade_required` / `unsupported_server` (upgrade the client/server pair).

## Select a port rule

On servers running v0.8.3 or later, reserve within a named port rule:

```bash
port-light reserve --rule development --count 2 --ttl 3600 --label wiki-test
```

Create the rule under Manage ports → Port rules first. Optional `--start` and `--end` bounds must fit inside it. The rule name is included in the pending request journal, so retry and recovery retain the original allocation request. Existing reservations remain active if the rule is edited or deleted. See [port management](port-management.md) for browser behavior and project assignments.
