# Changelog

Versions follow git tags and image tags (`stepaniah/port-light:vX.Y.Z`).

## 0.9.4 — 2026-12-22

### Added

- Add eight homelab entries to `known_ports`: Pocket ID (`1411`), Vaultwarden legacy WS (`3012`), Proxmox PBS (`8007`), Beszel (`8090`), Komodo (`9120`), Mealie (`9925`), Kopia (`51515`), and Glances (`61208`).
- Add dashboard keyboard shortcuts: `Ctrl/Cmd+K` (alongside `/`) focuses `#search` from any non-settings view, `Enter` on a numeric `#search` opens `#/port/N` directly, and `ArrowDown` moves focus from `#search` to the first visible matching `.port-cell` card.
- Match host names and descriptions when searching across multi-machine dashboards.

### Changed

- Enforce a `>= 1024` lower bound on unconstrained automatic port suggestions (`GET /api/ports/suggest`) and reservations (`POST /api/reservations`) when both `start` and `rule` are omitted (returning `400` if `end` or `PORT_RANGE_END` is `< 1024`), skipping privileged ports while keeping `PORT_RANGE_START`–`PORT_RANGE_END` for dashboard display and honoring explicit `start` or `rule` bounds verbatim.
- Render multi-machine waterfall boards progressively as each host responds and patch per-board DOM incrementally (`grid.js`), preserving focus on unchanged boards and batching `ResizeObserver` height reads before style writes.
- Cache unchanged Docker container inspects in a bounded summary-fingerprint cache (`docker_scanner.py`, re-inspecting only changed containers plus active `host` / `ns:` / `container:` joiners and targets), collapse host-netns `/proc` PID/inode collection into a single walk per container, and cache clean Compose tree scans via stat/glob fingerprints (`compose_scanner.py`, never caching incomplete or truncated scans).
- Overhaul `README.md`, `README.zh-CN.md`, and `docs/*.md`: interactive multi-host demo preview (`docs/screenshots/demo.webp`) and refreshed `v0.9.x` dashboard screenshot, zero-edit Docker Compose Quick Start with an optional Compose-file scan block, HTTP API endpoint table and split suggest/reserve examples in `docs/integrations.md`, updated module layout and structured Frontend/Observability sections in `docs/architecture.md`, manual operator CLI/MCP setup in `docs/ai-setup.md`, uniform index back-links across all guides, and updated bug report template (`v0.9.4`, Unraid Community Apps, optional Setup / Doctor report).
- Raise the minimum versions of Uvicorn to 0.55.0, PyYAML to 6.0.4, Pydantic to 2.14.4, HTTPX to 0.29.0, and Ruff to 0.17.6.

### Fixed

- Skip ephemeral Docker containers removed mid-scan (`NotFound`) instead of failing the scan, strip scoped IPv4/IPv6 `%zone` interface suffixes when parsing `ss`/`lsof` listeners, preserve case on `ns:` / `service:` / `container:` `network_mode` references, isolate `macvlan`/`ipvlan` concrete LAN Compose declarations (`mapping_source: "lan"`) from false conflicts with host wildcards or loopback binds, and guess `https://` URLs for Proxmox VE (`8006`) and Proxmox PBS (`8007`) in `URL_SCHEME=auto` mode.
- Fall back to Docker `compose_project` / `compose_service` container labels when grouping ports that have no matching local Compose file (`port-groups.js`).
- Isolate multi-host occupancy data, summary counts, and detail drawer state per host (`hosts.js`, `grid.js`, `app.js`, `detail.js`, `router.js`) so unloaded local views never inherit peer rows or summary counts, invalidate cached state and in-flight requests when a peer is removed or reconfigured, normalize deleted peer `#/h/<host>` routes back to `#/`, scope manual-label drafts to `(host, port)` with explicit `input` dirty tracking, and stabilize the port detail drawer across background refreshes (skipping redundant rerenders on unchanged rows, preserving edit focus, positioning the detail copy toast beside the port number, and preventing the mobile drawer from sitting behind the sticky header).
- Compose `.port-cell` `:focus-visible` focus rings with conflict and selected borders, and raise text, tinted status label, and primary button contrast in Solarized Light and Rosé Pine Dark to `>= 4.5:1`.
- Point occupancy scan-warning guidance to **Settings → Machines & scanning** across all seven locales and unify Simplified and Traditional Chinese terminology across UI and troubleshooting copy.

## 0.9.3 — 2026-11-26

### Added

- Pass the active UI locale (`en`, `fr`, `de`, `es`, `zh-CN`, `zh-TW`, `ja`) as `?lang=<locale>#support` when opening the official Supporter Key page from **Settings → Supporter Key**, updating live when the user switches languages without reload.
- Extract the full environment-variable reference, access control, custom port names, and data/privacy documentation into `docs/configuration.md`, upgrade `docs/README.md` into a categorized documentation hub, and feature NodeFinch as a sponsor in both READMEs.

### Changed

- Slim `README.md` and `README.zh-CN.md` into concise landing pages with clearer Docker socket proxy vs. Basic Auth guidance, keeping documentation links, sponsors, and support options prominent.
- Replace the slow/timeout-prone dynamic Docker Hub and GitHub tag badges in both READMEs with a reliable static version badge checked against `__version__` in release tests.

## 0.9.2 — 2026-11-26

### Added

- Add optional offline Ed25519 Supporter Key verification (`PORT_LIGHT_SUPPORTER_KEY` or **Settings → Supporter Key**), implemented in pure Python stdlib with zero new dependencies, zero outbound requests, and zero feature locks; invalid or corrupted stored keys stay isolated from occupancy monitoring, `/api/health`, and Doctor checks, and raw keys and full order IDs are never echoed by APIs, logs, or diagnostic reports.
- Add theme-matched metallic Harbor Beacon nameplates across all 22 built-in themes (11 palettes in dark and light modes), a Harbor Beacon Plaque in **Settings → Supporter Key** with a `Show beacon in header` toggle (`PORT_LIGHT_SUPPORTER_SHOW_HEADER`), an unactivated live theme showcase with an ephemeral in-memory header preview, a subtle dashboard footer, and a single startup notice when unactivated.
- Add full seven-locale UI translations (`en`, `fr`, `de`, `es`, `zh-CN`, `zh-TW`, `ja`), Playwright Supporter E2E smoke coverage (`npm run smoke:supporter`), and official support page links in READMEs, `.github/FUNDING.yml`, and the Unraid template.

### Changed

- Upgrade the top application bar to a balanced three-column layout with a centered command search bar, a `/` shortcut keycap, and a cleaner borderless action toolbar.

### Fixed

- Read populated two-machine host board widths atomically in `frontend/test/fleet-regression.mjs` to avoid reading detached placeholder nodes during initial occupancy refresh.

## 0.9.1 — 2026-11-25

### Changed

- Remove the redundant top-bar language shortcut button (`#btn-language`); language selection remains in **Settings → Appearance**.

### Fixed

- Allow same-origin mutating requests to `/api/*` and `/analysis/api/*` through TLS-terminating or host-rewriting reverse proxies and normalized host headers (honoring `Sec-Fetch-Site: same-origin`, `Forwarded`, `X-Forwarded-Proto`, `X-Forwarded-Host`, `X-Forwarded-Port`, default ports, and case-insensitive hostnames), fixing `403 cross-origin requests are not allowed` errors when saving language and other settings while continuing to reject `cross-site`, `same-site`, opaque `null`, malformed, and duplicate-header requests.

## 0.9.0 — 2026-11-24

### Upgrade notes

- Back up `/data` before upgrading: `analysis/state/analysis.sqlite3` migrates forward from schema v2 to v3, so downgrading to `0.8.5` requires restoring the pre-upgrade data volume backup for saved reports.
- Check `/data/port_light.json` when upgrading deployments that configure `PORT_LIGHT_PEERS` in default `auto` mode: `v0.8.5` automatically wrote `"peers": []` whenever any setting was saved, which hides the `PORT_LIGHT_PEERS` fallback (so `scope=all` would report `all:0/0`). If affected, set `PORT_LIGHT_SETTINGS_SOURCE=env`, delete the empty `"peers": []` key from `port_light.json`, or save peers in **Settings → Machines & scanning**.
- MCP `suggest_ports(reserve=true)` now defaults to a 3600s expiring lease when `ttl` is omitted and omits plaintext release tokens from tool results (matching `reserve_ports`). Use `port-light reserve --no-expiry` or the browser UI when permanent reservations are explicitly needed, and run `port-light requests` / `port-light recover` for any pending pre-upgrade journals.

### Added

- Link the Unraid Community Applications listing from both READMEs and deployment guides, with an installation badge and Apps-tab instructions.
- Add `port-light list` and `port-light rules` CLI commands, an MCP `list_rules` tool, `port-light requests --discard` for clearing expired pending journals, and `mcp-config --client` templates for `cursor`, `vscode`, and `gemini-cli`.
- Support relative Compose project folder paths in `port_rules`, add a `Conflicts` filter chip to the main grid, show status across other configured machines in the port detail drawer, render `rule_violations` and distinct intra-project Compose conflict messages in port details, and allow discarding pending reservation requests in the browser after probing server state.
- Add report deletion and clear-all actions in the troubleshooting workspace, a 90-day sliding session cookie, oldest-entry eviction when saved workbench reports or non-running temporary captures reach capacity, and `cursor` / `next_cursor` pagination for report history.

### Changed

- Raise the minimum versions of FastAPI to 0.162.0, Pydantic to 2.14.2, Uvicorn to 0.54.0, pytest to 9.2.0, Ruff to 0.17.3, and build to 1.6.1.
- Reuse a single persistent scan worker and cached full-range snapshot classification in `OccupancyMonitor`, share one SQLite connection across `history` and `agent_events`, and skip redundant `/api/health` polls on unchanged `304` responses.
- Pin direct peer and custom BYOK AI HTTP/HTTPS connections to validated `getaddrinfo` addresses with SNI preserved (blocking cloud metadata IPs `169.254.169.254`, `100.100.100.200`, `fd00:ec2::254` and self-loopback targets while delegating remote DNS and egress policy when `PORT_LIGHT_AI_PROXY` is set), move the pre-paint appearance script to `/static/boot.js` to enforce `script-src 'self'` CSP, validate and normalize proxied peer JSON payloads (including `/api/ports/{port}/history`), re-arm webhook events after ports leave `used` or `conflict` states (with optional `WEBHOOK_COOLDOWN_S`), and remove the superseded `/analysis/api/analysis/*` single-port preview runtime while keeping saved legacy reports readable, exportable, and deletable.
- Strengthen `HIDDEN_UNLOCK_PASSWORD` confidentiality: while locked, hide per-range `summary.hidden` and `free` deltas, return uniform `404` for non-visible ports on `/api/ports/{port}`, `/api/ports/{port}/history`, and `/api/observations/ports/{port}`, omit non-visible ports uniformly on `/api/observations/batch`, zero hidden counts on `/api/metrics`, and require unlock authorization on `/api/free-runs`, `/api/manual-ports*`, and unauthenticated allocation routes (matching peer proxy behavior).
- Default MCP `suggest_ports(reserve=true)` to a 3600s lease when `ttl` is omitted, save release tokens privately, and omit plaintext tokens from tool output.
- Harden CI and release automation: package `port-light-mcp` inside the Docker image, add live container HTTP healthcheck and wheel reinstall smoke checks, verify `CHANGELOG.md` release sections before pushing Docker images, protect `:latest` and Docker Hub descriptions from any non-`vX.Y.Z` tag, and fix nested Markdown badge link rewriting for Docker Hub.

### Fixed

- Filter `PortLightClient.list_occupancy()` to the requested port range, include host processes, reservation labels, and Compose service names in `compact_port()`, bypass environment proxies in `HttpTransport`, and remove uncommitted pending request files after deterministic rejections or `404` recoveries.
- Enforce `X-Hidden-Unlock` on proxied peer occupancy, history, and health scopes, validate hidden-port unlocks against the local Hub in multi-machine views, enforce writable settings on peer and AI connection tests, and block cross-origin state-changing `/api/*` requests.
- Attribute host-network containers per `(port, protocol)` without letting `EXPOSE` broaden listener bind scopes, ignore connected outbound UDP sockets in `lsof`, detect intra-project Compose bind conflicts without false IPv4/IPv6 wildcard overlaps, preserve `!reset`/`!override` tags across `compose.override.yml` and `extends`, retain observation baselines across degraded scans, and render saved legacy AI interpretations.
- Preserve upgrade compatibility for legacy `port_rules` project entries (including `./` prefixes, trailing slashes, tabs, order-independent cross-rule aliases, and incremental `PUT /api/port-rules` edits while untouched legacy rules remain) while rejecting newly introduced invalid project paths with `422`, reject inverted single-bound allocation ranges (`start` or `end`) with `400` instead of silently swapping bounds, fix `PORT_LIGHT_PEERS` environment fallback and password preservation across first-time `PUT /api/hosts` edits in `auto` mode, assign deterministic peer IDs when omitted in `env` configuration, retain the newest 5,000 events when proxying large peer history responses, return `503` on `GET /api/reservations/request` while a matching `POST /api/reservations` is still in flight, and probe `GET /api/reservations/request` (requiring confirmation unless `409`) before discarding pending browser reservation requests.
- Parse leading variable names and operators in Compose `${VAR:-${FALLBACK:?...}}` nested interpolations, preserve Swarm `mode` and emit valid service-level `ports` in conflict replacement snippets, show locked/unknown status instead of misleading `free` / `Unhide` controls on locked `404` port details, derive `overall_status` in `/api/observations/ports/{port}` directly from protocol-filtered entries, and escape all rendered peer fields and allowlist status CSS classes across the grid and detail drawer.
- Fix `port_store` file-memo invalidation across same-tick/same-size writes via `(st_dev, st_ino, _generation)` and lock all read paths, skip persisting empty reservation receipts while evicting oldest inactive receipts at capacity (active receipts are never evicted), and prioritize localhost/reservation entries over non-localhost manual entries.
- Confine Compose `include`, `env_file`, `project_directory`, and `extends.file` realpaths to `COMPOSE_SCAN_DIR` with non-blocking `O_NOFOLLOW` regular-file size limits, count include/glob expansions against `compose_scan_max_files`, enforce cumulative multi-document YAML node budgets, rewrite `substitute_vars()` to linear time with depth and output caps, prevent `/host/proc` helpers from falling back into container `/proc`, and follow `listen_scan_source()` priority without spurious `ss` degradations.
- Forward `X-Hidden-Unlock` in troubleshooting workspace requests and report exports, fix expired reservation receipt handling, serialize SQLite report writes under transactions, fix `port-light recover` deadlocks on `409` conflicts, wrap all `HttpTransport` socket/HTTP errors as `PortLightError`, update local host metadata immediately after settings saves, and restore custom theme editor target selection, hex validation, and preview rollback.
- Make Compose scanning optional in the Unraid template, omit empty Basic Auth variables, use current theme settings, and keep installation and upgrade guides aligned with pinned release versions.

## 0.8.5 — 2026-10-03

### Added

- A local troubleshooting workspace with port checks, scan history, saved reports, JSON export, and comparisons against earlier reports.
- Optional AI explanations linked to captured evidence, with a payload preview before each request and support for all seven interface languages.
- Saved AI connections for OpenAI, DeepSeek, OpenCode Go, and custom OpenAI-compatible services. Each connection can be edited, tested, selected, or deleted independently.
- TCP/UDP observation snapshots and change events for troubleshooting and report comparisons.
- A UI navigation hook for applications that add pages to the dashboard.

### Changed

- Organize settings by topic, group machine controls, and adapt the custom palette editor to the available width.
- Show port-management lists before editors and keep navigation visible. Prioritize failed and warning diagnostics above routine checks.
- Group consecutive ports, separate affected ports from related project ports, and show scan details as labeled fields.
- Shorten troubleshooting copy, localize sample values, and use green for successful connection and save results.
- Improve Automation setup, report actions, and layouts on smaller screens.

### Fixed

- Keep browser session credentials out of provider requests and reject keys mistakenly entered as model IDs.
- Preserve pending check conditions and expanded records during navigation and AI analysis; offer a retry when startup requests fail.
- Honor explicit proxy settings for provider connections and reserve OpenCode Go DeepSeek Flash output capacity for complete answers.
- Report incomplete model responses separately, remove internal source pointers from model input, and combine duplicate AI check suggestions.
- Preserve numeric capture order when limiting events recorded within the same second.

## 0.8.4 — 2026-09-13

### Added

- AI integration setup instructions and skill documents, available from Settings → Automation and included in the Docker image.
- A `port-light-mcp` entry point in the CLI package, plus `doctor` and `reserve_ports` tools. Reservations default to one hour and save release tokens locally.
- `mcp-config` to generate Codex and Claude Code configuration, and `verify` to check the adapter and instance without reserving ports.

### Changed

- The Automation panel starts with setup and usage examples. Manual configuration is expandable, with a copy fallback when the clipboard is unavailable.
- MCP can release reservations using saved credentials and recover pending requests after a connection failure.

### Fixed

- Refresh AI setup prompts immediately when switching the interface language.
- Recover after malformed or oversized MCP input, validate the initialization lifecycle, and negotiate only supported protocol versions.
- Forward connection and authentication variables into Docker MCP processes instead of setting only their parent process environment.
- Identify Docker Hub authentication and repository-update failures separately and document the token permissions needed to synchronize the description.

## 0.8.3 — 2026-09-09

### Added

- Compose project/service grouping with expandable contiguous port ranges.
- A local management page for Compose conflicts, replacement mapping snippets, reservations, and named port rules.
- Browser reservation recovery after a lost response, with release credentials retained in the current tab.
- Project range checks and rule selection in the allocation API, CLI (`--rule`), and MCP.
- Disposable single-machine and four-machine development previews and a shared local test command.
- Docker Hub README synchronization after release and repository metadata for Unraid Community Applications submission.

### Fixed

- Preserve rule identity when renaming and reject collisions with another rule.
- Disable local-only port actions when a remote machine is selected.
- Keep the search field usable on narrow screens with translated header labels.
- Escape quotes in dynamic HTML attributes so names and group identifiers cannot break their markup.
- Keep waterfall boards across the available width when their heights differ.
- Preserve card columns and mobile density inside expanded Compose ranges.
- Apply name and status sorting within grouped views and refresh the active management page from the toolbar.

### Changed

- Split API routes by domain, Compose decoding and port parsing into separate modules, and the peer editor out of the settings controller.
- Organize Python tests by domain.
- Align management page navigation, forms, and lists with the settings UI.
- Group port operations in the Manage ports dropdown and move setup diagnostics to Settings → Advanced.
- Shorten README feature lists, move installation instructions forward, and retain the dashboard screenshot.
- Update the Unraid template to v0.8.3 and document current submission requirements.

## 0.8.2 — 2026-09-08

### Upgrade notes

Upgrade the server and CLI/MCP together. Reservation creation now requires
`POST /api/reservations` with an `Idempotency-Key`; legacy GET mutations return
405. Stateless CLI reservations also require `PORT_LIGHT_REQUEST_KEY`.
Both Basic Auth variables must be nonempty, or both must be unset.

### Fixed

- Compose ranges support up to 4096 ports per declaration, with a 65536-mapping
  scan budget shared across files/includes. Exceeding either limit marks the scan
  incomplete instead of silently advertising dropped ports as free. Paired
  short-syntax ranges preserve corresponding container ports.
- Health responses omit diagnostic file paths while Basic Auth or hidden-port
  access is locked, including invalid authentication configurations.
- Partial or explicitly empty Basic Auth configuration fails closed with 503;
  Unicode credentials and hidden-unlock passwords compare safely as UTF-8.
- Reservations now atomically persist an idempotent receipt with the claim.
  CLI/MCP save a private recovery key before sending and recover the same claim
  and release credentials after a lost response by retrying identical arguments.

### Added

- `port-light requests` lists non-secret pending-request metadata;
  `port-light recover <ID>` retrieves still-active claims using GET only, even
  beyond the automatic retry window. Failed recovery/token saves retain the journal.
- Scan warnings identify the Compose file, range and resource limit with repair
  guidance in all seven languages. Diagnostics respect the hidden-data gate.
- Client error codes distinguish authentication misconfiguration, unavailable
  occupancy, and obsolete mutation interfaces.

### Changed

- Partially released requests can recover their remaining claims through GET;
  replaying POST still refuses reallocation. Malformed receipts fail closed.
- Creating reservations requires `POST /api/reservations` with a secret
  `Idempotency-Key`. Legacy mutating GET suggestions return 405. Upgrade CLI/MCP
  alongside the server; read-only GET suggestions continue working.
- Stateless CLI reservations (`--no-save --json`) require a caller-retained
  `PORT_LIGHT_REQUEST_KEY`. See the CLI guide for recovery and retention limits.

## 0.8.1 — 2026-09-07

### Added

- A dependency-free `port-light` command-line client with `doctor`, `check`,
  atomic `reserve`, and token-authenticated `release` commands. It supports
  human or versioned JSON output, stable exit categories, Basic Auth, agent
  tokens, custom CA bundles, one-hour leases by default, explicit persistent
  reservations, and `self` or all-peer checks.
- Private local reservation-token storage partitioned by server and port, with
  stateless JSON/stdin/environment alternatives for automation. The published
  container includes the `port-light` command, and the Python package installs
  with `pipx` or `uv tool`; releases attach a matching wheel to the same tag.
  Container-side tokens default to persistent `/data/cli-state` storage.
- `/api/meta` now advertises named client capabilities. Port suggestions accept
  `require_count=true` for an all-or-none requested count.

### Changed

- The MCP stdio server and CLI now share one tested HTTP client, response
  validator, and error model. Direct `python /path/to/mcp/server.py` startup
  remains supported from outside the repository.
- The backend, MCP server, CLI, Python package, and release gate now read one
  product version. JSON mode also covers argument-parser failures, and long
  options no longer accept unstable abbreviations.
- CI lints and tests the command-line package alongside the server, including a
  live server round trip for doctor, check, reserve, and release. It installs
  the built wheel in an isolated environment and builds the image to smoke-test
  both the CLI and MCP entry points.

### Fixed

- CLI and MCP responses now reject mismatched ports, invalid diagnostic data,
  malformed occupancy data, and unverified reservation scopes. Exact CLI
  reservations require the server capability that guarantees all-or-none
  allocation, preventing an older server from silently creating a partial
  reservation.
- CLI and MCP environment configuration now uses one shared client factory.
  Local token-directory creation failures use the documented error category,
  and unexpected MCP failures no longer expose internal exception details.

## 0.8.0 — 2026-09-04

### Added

- Setup / Doctor checks settings storage, snapshot freshness, host-listener trust, Docker access, Compose discovery completeness, and recent degraded events.
- Doctor reports can be copied or downloaded as JSON. Reports use an aggregate allowlist and omit machine identity, peer details, ports, paths, credentials, environment values, and degradation scopes.

### Changed

- Settings writes now contain only changed fields. Saved overrides can be removed to restore their environment or default value.
- Settings and peer edits use independent save queues and status messages. The settings page keeps drafts, confirmed values, and in-flight revisions separate.
- Settings page event handling and save coordination now live behind a mounted page controller.

### Fixed

- Older settings or peer responses no longer replace edits made while a request is in flight.
- Reverting a setting to its confirmed value clears its pending state, and switching Settings categories returns the page to the top.
- Custom palette save, import, and delete failures are reported in the palette editor instead of the general autosave status.
- Doctor prioritizes current Docker and Compose access failures over older scan results, and report copying falls back when the Clipboard API is unavailable.

## 0.7.9 — 2026-09-04

### Changed

- Settings changes now save automatically. Writes are debounced and serialized, and newer edits remain pending until their own save completes.
- The default waterfall layout caps its column count at the number of displayed machines, allowing one- and two-machine dashboards to use available desktop width.
- The English and Simplified Chinese READMEs now include a dashboard screenshot made with fictional host and service data.

### Fixed

- Pending settings edits survive navigation and custom-theme changes. Responses from earlier saves no longer replace newer machine credentials or theme choices.
- Incomplete machine entries remain editable instead of being silently removed during automatic saves.
- Saved-setting source hints and scanner status badges update without resetting the form.

### Development

- Consolidated GitHub Actions into CI and Release. CI runs on `main` pushes and pull requests targeting `main`, cancels superseded runs, and runs Ruff once while retaining all Python and frontend checks.
- Release requires successful CI for the exact tagged commit on `main`, publishes the multi-architecture images, then creates the GitHub Release. Version tags no longer trigger a duplicate test run, and manual `dev` image publishing has been removed.

## 0.7.8 — 2026-09-03

### Added

- Light variants for Nord, Dracula, Tokyo Night, One Dark, Everforest, Rosé Pine, and Kanagawa. All ten built-in palette families now support both light and dark modes, including system-mode changes and cached startup appearance.
- A refresh-interval slider in Settings shows the recommended peer capacity for each cadence while preserving custom values loaded from configuration.
- Optional machine descriptions appear below host titles. Both the local machine and saved peers support notes of up to 120 characters.

### Changed

- Multi-host dashboards now accept up to 32 peers. Settings offers a responsive waterfall (default) and an optional tabbed view, on desktop and mobile alike.
- Refresh intervals at or beyond the recommended 32-peer capacity explicitly explain that slower polling reduces traffic without increasing the product limit.
- Peer refreshes use bounded concurrency and overlapping refresh triggers coalesce into one pending round. `scope=all` peer checks are also capped at six concurrent requests.
- Saved peer rows are collapsed by default in Settings so larger fleets remain manageable.
- Multi-machine layout lives under Appearance → Cards, with miniature layout previews and an explicit checkmark and selected label.

### Fixed

- The refresh slider no longer inherits the rectangular text-field focus shadow; keyboard focus is shown around its circular thumb.
- Choice controls no longer show a clipped vertical focus line on pointer clicks. Layout cards and segmented choices retain a separate keyboard-only focus outline.
- Local event notifications refresh only the hub; remote polling follows the selected interval. Full-fleet refresh requests retain priority when events overlap.
- Superseded refresh queues cannot cancel a newer hidden-port unlock request.
- The Catppuccin light preview now uses its palette colors instead of the default dark swatch.
- System appearance changes no longer re-enable palette controls when settings are read-only.
- Occupancy warning guidance now opens on pointer hover only from the info icon, rather than from the entire warning row. Focus and click controls are unchanged.

## 0.7.7 — 2026-09-03

### Added

- Local machine name, scanner selection, Compose scan depth, excluded folder names, and file limit can be managed from Settings. Deployment paths, mounts, and permissions remain deployment configuration.
- Occupancy warnings open troubleshooting guidance on hover, focus, or click, including checks for scanner failures and instructions for upgrading from v0.7.6.

### Changed

- Card summaries omit wildcard addresses (`0.0.0.0` and `::`) while preserving specific addresses. Full bindings remain in port details, with clearer descriptions of wildcard listeners.
- Updated scanner settings, diagnostics, and bind-address copy in all seven interface languages. Technical troubleshooting documentation is maintained in English.

### Fixed

- Compose discovery no longer enters directories beyond the selected scan depth. Excluded folder names prevent discovery in unrelated data directories.
- Repeated scanner failures are rate-limited independently of recent health-event history, including when more than 20 distinct failures occur.
- Invalid scanner selections no longer silently enable every scanner. Occupancy checks and allocation fail closed while the settings page remains available for repair.

### Upgrade notes

- No mandatory configuration migration is required. Keep `latest` if already in use, or update a pinned image tag to `v0.7.7`, then pull and recreate the container.
- Image updates do not grant Docker socket or directory permissions. Apply deployment changes with `docker compose up -d port-light`; `docker compose restart` does not apply changed environment variables, groups, or mounts. See [Troubleshooting](https://github.com/StepaniaH/port-light/blob/v0.7.7/docs/troubleshooting.md#upgrading-from-v076).

## 0.7.6 — 2026-09-03

### Added

- Cards can optionally show compact bind-address summaries, with independent IPv4 and IPv6 controls. Wildcard listeners are labeled as all interfaces, multiple addresses collapse to `+N`, and full values remain in the port details and card tooltip.

### Changed

- A background occupancy monitor now owns scanning, snapshot/ETag caching, history, webhooks, and SSE notifications. HTTP routes read completed snapshots; manual and hidden-port writes update stored state without rescanning host sources.
- `scope=all` fetches peers concurrently. Peer requests validate every DNS answer, disable environment proxies, and still reject redirects. DNS rebinding limits are documented in the security policy.
- The frontend API module returns data without importing views. The app coordinates polling, SSE, grid/detail rendering, and detail refresh callbacks.

### Fixed

- Bind-address switches no longer repeat the environment or saved-setting source below each control.
- Card bind summaries exclude manual reservations without bind information, include implicit Compose wildcard bindings, and normalize IPv4-mapped IPv6 consistently. IPv6 elision preserves leading and trailing `::`.
- Enabled scanner failures retain previous observations, suppress history/webhook transitions, and block allocation. Unknown occupancy is shown explicitly; health exposes readiness and scanner state.
- Unreadable or invalid port data is preserved and returns `503`, preventing later writes from replacing existing entries.
- The free-port planner reserves a whole range atomically and reports conflicts and storage failures without closing the dialog.
- Slow background scans no longer hold the publication lock or ASGI event loop. Refresh deadlines bound startup and shutdown; timed-out workers cannot accumulate or publish late results.
- History database failures appear in health degradations; failed history reads return `503`.
- Truncated Compose scans cannot produce reservations or advance the history baseline.
- Detail lookups outside a previously cached grid range use the requested port's snapshot data.

### Development

- Added a Chromium smoke flow with two temporary instances covering startup, details, a saved label, bind-address settings, batch reservation conflicts and retries, and host switching; frontend CI runs it after module tests.
- The background-observation test waits for history completion independently of SSE publication, avoiding a race on slower systems.

## 0.7.5 — 2026-09-02

### Fixed

- Reserved batches are selected and saved atomically. Concurrent requests receive different ports, and a failed write does not return an unsaved reservation. `scope=all` now returns `503` if any peer map is unavailable or incomplete.
- Each API reservation returns a release token. Only its hash is stored, and the matching token is required by `DELETE /api/reservations/{port}`. Manual entries use their existing endpoint.
- History records complete host snapshots, including transitions to `free`, and peer history opens for the selected host. Hidden history and active leases follow the hidden-port access controls.
- Detail actions and multi-host switching no longer fail because of missing module imports or reuse data from another host. Hidden-port changes now require the same authorization as hidden-port reads.
- SSE connections use cancellable asynchronous waits. Listener, Docker, and Compose changes continue to use periodic ETag polling.
- When Basic Auth is enabled, anonymous health responses omit degradation scopes that may contain local names or relative paths.
- Agent event reads and writes now share the same SQLite lock.

### Changed

- Frontend CI now runs ESLint's `no-undef` rule before the browser-module tests.

## 0.7.4 — 2026-08-27

### Fixed

- Unsaved appearance previews no longer leak into the next page load: the `localStorage` copy is written only when settings are saved, reverted, or first loaded from the server (`state.js` is now its single writer), so a discarded theme or locale no longer flashes on reload and deleting a selected custom theme clears the stale reference everywhere.

### Changed

- Appearance panel order: the language picker now sits at the top of the section, above theme and cards.
- Internal: `app.js` no longer carries duplicate copies of the dom/modal helpers left behind by the module split; its imports now match what it uses (no behavior change).
- Internal: `safe_http_url` lives in `backend/netaddr.py`; importing `classification` no longer pulls the Docker scanner.
- Internal: the unused `machines` writer API is gone from the store — older data files carrying a `machines` array still load. `/api/meta` no longer echoes `theme_mode` / `theme_palette` / `grid_density` / `refresh_ms` (nothing consumed them; appearance lives on `GET /api/settings`).
- Internal: the occupancy snapshot cache (in-flight dedupe, TTL reuse, serve-stale) lives in `backend/occupancy_cache.py`; API behavior unchanged.
- Internal: repeated store reads reuse a stat-keyed memo, so the SSE change-detector no longer re-parses the data file every half second; hand edits still apply immediately.

## 0.7.3 — 2026-08-26

- Localization: three new interface languages — Français, Deutsch, Español — alongside
  tooling that keeps every locale in lockstep (placeholder parity and unused-key tests,
  plus `scripts/locale-scaffold.py` for adding copy).
- Appearance: build your own palettes in a new advanced theme editor — start from the current palette, tweak the 15 core colors, save named custom palettes server-side (`<data-dir>/themes.json`), import/export as JSON. Selection rides the existing `theme_palette` setting as `@custom:<id>`; deleting a selected theme resets to built-in.
- Display: the two display sliders are replaced by one card-density choice with three
  visual presets — Loose / Standard / Compact (`GRID_DENSITY`, default `standard`; legacy
  `comfortable` behaves as `standard`). Text size is fixed again; the unreleased
  `card_scale`/`text_scale` settings are gone. The sample-card preview stays.
- Settings API: `GET/POST/PUT/DELETE /api/custom-themes`; `GET /api/settings` responses gain `custom_themes`. Writes refuse when settings are readonly.

## 0.7.2 — 2026-08-25

- The Automation connect card no longer hardcodes the docker-exec MCP endpoint: the backend now exposes its listen port via `/api/meta` (`PORT_LIGHT_PORT`, new env var, default `2100` in the Dockerfile/compose) and the snippet is built from it, falling back to a `<port>` placeholder with a hint explaining the container-internal target (all four locales)
- `skills/port-light/SKILL.md` no longer tells agents to export a literal `http://127.0.0.1:2100`; it points at whatever URL you use to open the dashboard, so host-mapped ports and reverse proxies work
- The Dockerfile `HEALTHCHECK`, container `CMD`, and the compose healthcheck all read `PORT_LIGHT_PORT` instead of repeating the port

## 0.7.1 — 2026-08-25

- Settings gains an **Automation** tab: copy-paste MCP registration (docker-exec or source forms), agent-skill install hint, curl examples, live usage activity, and an active-leases list with release buttons
- `GET /api/ports/suggest` calls are now recorded locally (time, count, scope, label, leased — never tokens or IPs) and summarized under `/api/meta` → `automation.agent_events`; retention follows `HISTORY_RETENTION_DAYS`
- Lease visibility: cards whose reservation carries a TTL show a badge on the grid and an expiry countdown in the detail drawer
- The published image now includes `mcp/server.py` and `skills/port-light/SKILL.md`, so Docker users can register the MCP server without cloning the repo
- Themes: brightness (system / light / dark) and color palette are now independent controls; the palette list shows one entry per family and follows the chosen brightness. Replaces the `theme` setting with `theme_mode` + `theme_palette` — saved values migrate automatically; the `THEME` env var is replaced by `THEME_MODE` and `THEME_PALETTE`.

## 0.7.0 — 2026-08-24

### Added

- Local history: state transitions are recorded to `history.db` in the data volume (default 7 days, `HISTORY_RETENTION_DAYS=0` disables). The detail drawer lists recent changes; `GET /api/ports/{n}/history?hours=N` queries it.
- Live updates over SSE: `GET /api/events` pushes a refresh hint when the scan key or store generation changes; the UI pulls immediately. Interval polling remains as fallback.
- Optional webhooks: get a JSON ping when a port starts being used or two Compose projects collide (`WEBHOOK_URL`, `WEBHOOK_EVENTS`, `WEBHOOK_SECRET`). Fire-and-forget; failures show up as degradations.
- Free-port planner: a new toolbar action finds the largest contiguous free runs in the current range and can reserve one for you (`GET /api/free-runs`).
- Name ports with labels: `port-light.port.<container-or-host-port>.name` (and `.category`) on a container override the known-services name for its published rows.
- `GET /api/metrics` (opt-in via `METRICS_ENABLED=1`): Prometheus text exposition of used / configured / free counts, hidden ports, degradation count, and Compose file stats. Aggregates only; Basic Auth applies.
- Degraded scans are no longer silent: when Docker is unreachable, the listen table is untrusted, `ss` fails, or the data file is quarantined, one line goes to the log (`PORT_LIGHT_LOG_LEVEL`, default `warning`) and the newest events appear in `/api/health` under `degradations`.
- When a background rebuild runs long (slow `ss`, big Compose tree), polls now get the last good occupancy snapshot with `summary.stale: true` instead of blocking; stale results are never cached.
- Agent-facing port suggestions: `GET /api/ports/suggest` returns ports that are available in the latest scan, with optional reservation, label, expiring leases (`ttl`), and `scope=all` across configured peers. Setting `AGENT_TOKEN` requires a matching `X-Agent-Token` header.
- Automation integrations: a dependency-free MCP stdio server (`mcp/server.py`, six tools), an agent skill under `skills/port-light/`, and reference docs in `docs/integrations.md`. Settings → Advanced shows what the instance currently exposes (`/api/meta.automation`).

### Changed

- The frontend is now a set of native ES modules under `/static/js/` (state store, data layer, router, grid, detail drawer, settings), with `app.js` reduced to boot and event wiring. Module chunks revalidate (`Cache-Control: no-cache`); classic assets keep their immutable cache and `?v=` busting. Still no build step.
- IP-address and protocol normalization helpers from the four scanners are consolidated in `backend/netaddr.py`. No behavior changes.
- Occupancy classification moved from `backend/main.py` into `backend/classification.py`; Docker publish rows are typed (`PortMapping`) and grid rows documented as `OccupancyRow`. No API or behavior changes.
- The repo now has a `.gitignore` (bytecode, virtualenvs, `.env`, `data/`, `custom_ports.json`).
- The frontend modules are covered by a stdlib-only test suite (`node --test`, no npm) and CI additionally runs Python 3.13.

### Fixed

- A Compose file that fails to parse (bad YAML, unreadable, not a mapping) no longer vanishes from the map: the stack is flagged like any other `compose_incomplete` case (amber pill) and reported in `/api/health` degradations. Empty YAML documents still parse as no services.
- Compose files are loaded once per scan instead of up to three times (include discovery, macvlan names, service parsing).
- Bare-metal installs never saw listening ports: the `ss` invocation carried a help flag that exits 0 with usage text, which was mistaken for an idle machine. The flag is gone, and unparseable `ss` output now falls through to the next variant instead of counting as "nothing listening".
- A webhook URL with embedded credentials is now ignored (same policy as peer URLs), and failed deliveries report only the hostname.
- The first degradation report after startup is no longer swallowed when the monotonic clock is younger than the repeat-suppression window (fresh containers and CI machines).

## 0.6.0 — 2026-08-16

### Added

- One UI can show occupancy maps from other Port-Light instances (LAN / Tailscale). Each machine still scans itself; this instance only pulls `GET /api/ports` and `/api/health`. Desktop uses side-by-side columns; under 900px a host switcher shows one map. Search, sort, range, and kind chips apply to every map. Hide, labels, and add stay on this machine. Configure peers on Settings → Occupancy, or `PORT_LIGHT_PEERS` when settings are env-locked. Older releases that already serve `/api/ports` work as peers. A Docker bridge hub often cannot reach Tailscale `100.x` — use a LAN IP, or `network_mode: host` on the hub.
- A failed host column can be retried without waiting for the next occupancy poll.

### Changed

- `GET /api/hosts` returns the saved peer username so Settings can refill the field. The password is still never echoed.

### Fixed

- Leaving Settings with unsaved changes prompts on the logo click (and Esc) before the hash changes, so a suppressed `confirm` during `hashchange` cannot trap you on the page.
- An unwritable data directory returns 500 with `permission denied` instead of a tempfile errno.

## 0.5.5 — 2026-08-16

### Changed

- Settings splits into Appearance, Occupancy, and Advanced, so theme palettes are not on the same scroll as Compose scan depth and host paths.
- FastAPI / Pydantic / pytest minimums, and GitHub Actions `checkout` / `setup-python` / QEMU / docker-login majors.
- Occupancy Settings shows the toolbar range (the range the map is using). Turning auto-refresh off dims the interval field.
- Known-port table: Transmission on 9091 (access), plus n8n, Proxmox, wg-easy, Frigate, Calibre-Web, Homebridge, Komga, Actual, Technitium, Z-Wave JS UI.
- Compose scan walks directories named `data` (only `.git` / `node_modules` / venvs stay skipped).

### Fixed

- Discarding Settings reverts the live theme, density, and language preview.
- Typing a manual-port label in the detail drawer is no longer wiped by auto-refresh.
- Compose `${VAR}` interpolation no longer reads Port-Light's own environment (`HOSTNAME`, `PORT_RANGE_*`, …).
- Turning on the Hidden chip no longer renders an empty grid before the include-hidden payload arrives.
- Switching language on Settings updates the unsaved status string; the host "settings source" row is translated.
- Unquoted Compose `22:22` / `8080:22` is occupancy, not a dropped YAML 1.1 sexagesimal integer.
- `include.project_directory` re-roots `.env` / `env_file`; nested includes inherit the parent interpolation env.
- `compose.override.yml` `ports: !reset` replaces the base file’s ports instead of unioning both.
- `ss` uses `-n` so `:ssh` / `:http` still count; a loopback listen no longer hides a public Docker/Compose bind.
- Traefik/homepage URLs attach to the app publish, not every sidecar; unmatched `VIRTUAL_PORT` / label port fall through to 80/443/8080/8443 or the lowest mapping; Caddy `*.home.arpa` is not a live link.
- Unraid `[PORT:n]` uses the host mapping when the container port was remapped; it is dropped when mappings are known and `n` is not published.
- Host-network inode-only Traefik/homepage URLs stay on 80/443/8080/8443 (or the lowest attributed listen), not every sidecar.
- Included Compose files are not scanned as their own stack; `external: true` networks with a static IP plus `expose` are LAN occupancy when Docker is down.
- Host-network Compose leftover `ports:` is ignored (Docker ignores it); `expose:` still counts.
- `container:` joiners match a unique id prefix of at least 12 characters, not a short prefix of another container.
- Sibling Compose includes share macvlan names; `path: [base, overlay]` overlays instead of unioning both files' ports.
- Including a shared `compose.yml` no longer auto-merges that directory's `compose.override.yml`.
- `network_mode: !reset` returns to bridge, so leftover host `expose` is not occupancy.
- Empty Docker `HostIp` is dual-stack (`0.0.0.0` and `::`); a stopped mixed static+ephemeral publish still recalls the last ephemeral host port.
- Stopped macvlan still uses `IPAMConfig` static IPs; Homepage/wud `{{hostname}}` hrefs are not occupancy links.
- Traefik URLs follow the Host() router's service port, not the first `loadbalancer.server.port`.
- A bridge container's PID no longer steals a host listen socket.
- Discarding a detail hide/label error no longer lights the map-sync banner; empty-grid search keeps focus in the search box.
- The Hidden chip is restored with `include_hidden`; unlock failures stay in the modal instead of sticking a password in session storage; unlock does not race the occupancy poll.
- Desktop detail no longer traps Tab; Close is auto-focused only when the drawer opens; numeric search neighbors are capped; settings segmented controls and the port-copy control have accessible names.
- Turning the Hidden eye on persists `showHidden`; a manual-port label draft restores only for the same port; the last-refresh time and sync-error banner remeasure the sticky header.
- Hidden unlock aborts the in-flight occupancy poll so a locked response cannot clobber the unlocked map; focus returns to the Hidden chip or count that opened the modal.
- Copy-on-click toasts the cell (or detail port) still on screen; the grid is `aria-busy` on every poll; re-picking the current language is not unsaved; the unlock password field is required.
- `include.project_directory` also re-roots nested `include:` paths and `extends.file`, not only `.env`.
- `services: !override` / `!reset` replaces the mapping (or that service); overlay / extends copies `deploy.ports` the same way as `ports`.
- Unquoted Compose `.env` values drop inline comments (`8080 # public`); interpolation understands `:+` / `+` and nested `${}`.
- A mobile detail overlay marks the skip link, header, and views `inert`, traps Tab even before focus is inside the panel, and drops both after a resize to desktop.
- Hiding a free port still occupies the map when included: `include_hidden` emits `status: "free"`; `GET /api/ports/{N}` no longer 404s that cell; numeric search uses `hidden_occupancy` instead of painting every hidden stub configured.
- Locked numeric search no longer paints an unknown hit as configured; opening a 404 only claims a locked hide when hidden ports are actually withheld.
- Stopped Docker last-publish recalls evict the oldest mapping, not the whole cache.
- Locked numeric search probes `GET /api/ports/{N}` so a withheld occupied port is not painted free; a real free hit still goes green after the lookup.
- `extends.file` interpolates the base file’s top-level `env_file`, not only its sibling `.env`.
- Occupancy `If-None-Match` accepts weak tags and lists; container/compose rows are sorted so a Docker reorder is still `304`.
- Compose `${VAR:?}` / `${VAR?}`, a missing required `env_file`, a missing `include` path, or a missing `extends.file` no longer keep the rest of that project’s declared ports (Compose would refuse the stack). `summary.compose_incomplete` turns the Compose pill amber. `required: false` env files may be absent; `${VAR:?}` still interpolates from top-level `env_file` after `.env`.

### Performance

- Free-count is occupancy-in-range, not a loop over every port in the toolbar range.
- Docker / listen / Compose scans are reused for a couple of seconds so `#/port/N` does not walk the trees again after the grid poll.
- Unchanged occupancy polls return `304` without classifying or hashing the map again.
- Known-port prefetch during numeric search coalesces to one grid render.
- Concurrent occupancy polls share one in-flight Docker / listen / Compose scan.

## 0.5.4 — 2026-08-15

### Added

- Public bind-scope filter. Access ports listening on all interfaces get a warning in the detail drawer.
- Manual ports can be renamed from the detail drawer.
- Last successful refresh time next to the scanner dots.
- Arrow keys on occupancy counts and kind chips.
- Confirm before deleting a manual port.
- Distinct known-port names (iSCSI, SIP, RTSP, Jaeger, OTLP, Zabbix, Git daemon, …).
- Host-network Compose `expose:` entries count as host ports.
- `Content-Security-Policy` on every response.
- `GET /api/ports` supports `If-None-Match` / `304`.
- Click the port number in the detail drawer to copy it.
- Unraid `net.unraid.docker.webui` labels become detail-panel URLs.
- Compose top-level `name:` is the project label in the detail drawer (conflicts still key off the folder).
- Ctrl/Cmd+S saves the settings page.
- Compose `extends` (same file or `file:`) contributes `ports` / host-network `expose`.
- Text search looks at the whole occupancy map, not only the toolbar range.
- nginx-proxy `VIRTUAL_HOST` / `LETSENCRYPT_HOST` (env or labels) become detail-panel URLs. `VIRTUAL_PORT` picks which published mapping gets the link (default 80; a lone mismatched publish still gets it).
- Traefik `HostHeader()`.
- `/proc` inode walk fills process names when `ss` is not used (the usual `/host/proc` mount).
- `compose.prod.yml` / `docker-compose*.yml` variants are scanned, not only the default filenames.
- Swarm `deploy.ports` contribute declared host ports.
- macvlan/ipvlan container IPs plus `EXPOSE` show as LAN occupancy.
- Swarm `mode: host` without `published` uses `target` as the host port.
- `/api/health` reports `listen_source` (`host_proc` / `ss` / `proc`). The Host pill is green for host-network `ss`, not only `/host/proc`.
- Occupancy summary includes `compose_truncated` / `compose_files` when the Compose walk hits `COMPOSE_SCAN_MAX_FILES`, and `hidden_ports` (unlocked) so numeric search does not paint a hidden cell free.
- Named appearance presets on Settings (Gruvbox, Catppuccin, Nord, Dracula, Tokyo Night, One Dark, Solarized, Everforest, Rosé Pine, Kanagawa) with a swatch picker.
- Compose macvlan/ipvlan `ipv4_address` / `ipv6_address` plus `expose` / published `target` count as LAN occupancy when Docker is not running. Driver definitions may live in `include:` / `extends.file`; child `networks:` overlays the parent.
- `network_mode: ns:/proc/1/ns/net` (and a `ns:` path that is the host pid 1 netns) is treated like `host`.

### Fixed

- Compose `127.0.0.1:host:container` (and long-syntax `host_ip`) now feeds bind scope when nothing is listening yet.
- `${VAR:-default}` treats an empty value as unset. `${VAR-default}` is also understood.
- A truncated `port_light.json` is moved aside instead of being overwritten with an empty store.
- Two Compose bind IPs on the same service were collapsed to one row.
- Traefik `Host(\`a\`, \`b\`)` only kept the first hostname.
- A string value in `custom_ports.json` no longer blows up the known-port table.
- Tab trap in the detail drawer skipped `position: fixed` controls.
- Sibling `.env` lines that start with `export ` are understood.
- Compose `include.env_file` interpolates the included file.
- `traefik.enable=false` no longer contributes Traefik Host URLs.
- Long-syntax `published: "5353/udp"` was dropped instead of recorded as UDP.
- A UTF-8 BOM on `.env` hid `export KEY=` lines.
- Guessed access URLs used `localhost` even when the port was bound to a LAN address only.
- Included Compose files were tagged as their own folder, so two stacks sharing `include:` looked like a conflict with `shared/` — or the second stack lost the ports entirely.
- Host port `0` / `65536` publishes (ephemeral / junk) no longer become occupancy cells.
- `ss` without `-H` (BusyBox / older iproute) is used when `ss -tulnpH` fails.
- Compose `$$` is a literal `$`. A UTF-8 BOM no longer hides the compose file.
- A junk row in `manual_ports` / `hidden_ports` no longer 500s occupancy.
- Binding a specific public IP is `public` (the Public chip and access-port warning), not LAN. Guessed links stay on localhost unless `URL_HOST` is set.
- A stopped container still claimed its published port as configured (it was painted free with the container name).
- Two Docker bind IPs on the same container were collapsed; bind scope ignored Docker `HostIp`.
- Compose `include.path` as a list crashed the scan.
- Caddy `caddy: reverse_proxy …` was turned into a fake `https://reverse_proxy` link.
- IPv6 zone ids (`fe80::1%eth0`) and hex-mapped `::ffff:c0a8:10a` now normalize.
- Compose top-level `env_file` (and `path:` mappings) interpolates published ports.
- `ss` `tcp4` / `udp4` rows were dropped.
- Custom `is_access_port: "false"` was treated as true.
- Free occupancy cells and `#/port/N` never opened the detail drawer (only used/configured rows were in the payload).
- Legend `used` / `configured` counted every occupied port while `free` used the toolbar range.
- A junk row in `manual_ports` still 500'd POST/PATCH/DELETE.
- Host scanner health was green whenever `/proc/net/tcp` existed, including a bridge container without `/host/proc`.
- A hidden port still counted as free in the legend.
- A paused or restarting container was painted configured (the host bind is still held).
- Two folders named `wiki` were treated as one Compose project (conflicts dropped, ports lost).
- A non-UTF-8 compose file aborted the whole Compose scan.
- `${VAR:?err}` / `${VAR?err}` never interpolated, so declared ports vanished.
- YAML `8080: 80` mapping entries and `8080:80/TCP` were dropped.
- `network_mode: service:…` / `container:…` still counted that service’s `ports:` as host occupancy.
- `extends.file` ignored the base file’s sibling `.env`.
- Compose `!reset` tags made `yaml.safe_load` discard the file.
- Host-network `EXPOSE` painted running containers green even when nothing listened.
- An empty `/host/proc` listen table fell through into the container netns.
- Traefik `entrypoints=web` links were always `https://`; `HostRegexp` templates became fake URLs; Caddy `http://host` was dropped.
- Traefik/Caddy links were copied onto every published port of the container.
- Link-local and `172.17.0.0/16` binds were treated as LAN for guessed URLs.
- Hidden occupied ports opened the detail drawer as free.
- Tab from the occupancy grid was trapped in the drawer on desktop.
- Escape cleared search before closing the detail drawer.
- Numeric search neighbors could exceed port 65535; digit search ignored kind filters for occupied neighbors.
- The hidden-port legend counted ports outside the toolbar range.
- Docker IPv6 `HostIp` values like `[::1]` were stored with brackets.
- Compose `include: ../shared/*.yml` globs were ignored.
- A TCP listen hid UDP occupancy on the same port (Docker publish or Compose).
- `network_mode: container:…` joiners of a host-network container were not attributed.
- Host-network worker/child PIDs were missed (only the container init pid).
- macvlan/ipvlan IPv6 (`GlobalIPv6Address`) occupancy was dropped.
- `GET /api/ports/{N}` synthesized a free stub for a hidden occupied port when `include_hidden` was off.
- Saving settings reset the toolbar range even when the form range was unchanged.
- The Running chip ignored paused/restarting containers (the bind is still held).
- Created/dead/removing containers were labeled exited in the detail drawer.
- Compose `extends` plus `ports: !reset` still inherited the parent’s ports.
- `/host/proc` without `1/net/tcp` fell through to `ss` / container `/proc`.
- YAML `{53/udp: 53}` and short `53/udp:53` were dropped.
- Swarm `mode: host` with `published: 0` / `""` dropped the mapping instead of using `target`.
- A dual-stack publish with an empty HostPort on one family lost that bind IP.
- macvlan/ipvlan secondary addresses and `IPv6Address` prefixes were ignored.
- Numeric search painted locked-hidden hits as free, and kept synthetic free neighbors under the in-use filter.
- `#/port/N` flashed a free detail before the lookup returned.
- Showing hidden ports hid occupancy cells (`.hidden { display: none }` also matched `.port-cell.hidden`).
- `ss` `tcp6` / `udp6` `*:443` was stored as IPv4 `0.0.0.0`.
- Long-syntax `target: "53/udp"` (and `mode: host` with that target) was dropped.
- SCTP occupancy was treated as TCP, so it conflicted with a TCP bind on the same port.
- A bridge container without a trusted host listen table still scanned `ss` / local `/proc` and painted container listeners as host used.
- Occupancy could tear across two unlocked reads of `port_light.json` (manuals vs hidden).
- `https://nas:192.168.1.10`-shaped extra_hosts values survived as detail URLs.
- `docker_available` stayed green after the Docker client failed to open.
- Tailscale 41641 had no access chip (unlike WireGuard) and would have guessed `http://`.

### Changed

- Occupancy JSON is written atomically (tempfile + `os.replace`).
- Compose conflict requires overlapping bind addresses **and** the same protocol, not just the same port number in two projects.
- `URL_HOST` may be an IPv6 address; guessed links use `[addr]:port`.

## 0.5.3 — 2026-08-15

### Added

- Keyboard navigation on the language dropdown (arrows, Home, End).
- Arrow keys, Home, End, Page Up, and Page Down move between occupancy cards; Enter still opens the detail panel. Closing the drawer returns focus to that card.
- Known-port names for Nginx Proxy Manager (81), SNMP, LDAP, syslog, and Homarr.
- Almost-unique defaults: TeamSpeak, Palworld, etcd, ZooKeeper, UniFi 8843/8880, Winbox, RouterOS API, Tor SOCKS, Privoxy, Transmission peer, Tailscale, SNMP trap, Plex GDM.
- `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, and `Permissions-Policy` on every response. API JSON is `Cache-Control: no-store`. `/static/` is a long-lived immutable cache (`?v=` busts).
- Skip link to the port grid.
- README screenshot of the redesigned grid chrome.

### Fixed

- UDP and localhost filter chips were not wired to the locale files.
- HTML entry (`/`) is served with `Cache-Control: no-cache` so a new `?v=` actually loads.
- Unlock-hidden used the wrong poll payload after refresh abort landed, so a wrong password could not be detected.
- Adding a manual port now keeps the dialog open and shows an error if the request fails.
- Hide, unhide, and delete failures show in the detail panel, not only next to the scanner dots.
- Duplicate `settings.discard` key in the English locale file.

### Changed

- Name sort uses the active UI locale. Occupancy counts expose a group label. Empty-grid copy distinguishes “nothing in range” from “filters hid everything”.
- In-flight `/api/ports` requests are aborted on the next refresh so a slow poll cannot overwrite a newer grid. A failed refresh shows a short error next to the scanner dots instead of looking idle.
- Docker socket client is reused across health checks and scans (5s availability cache). A successful container list marks Docker available so the next health check can skip `ping`. Health runs after the occupancy scan on the same tick.
- Occupancy polling does not rebuild the grid when the payload is unchanged, and pauses while the tab is hidden.
- Card labels wrap to two lines instead of a single ellipsis. The full string stays on `title`.
- Compose override files (`compose.override.yml`, `docker-compose.override.yml`) are scanned. A Compose conflict is two **projects** claiming the same host port, not two files in the same stack.
- Loopback bind scope covers the whole `127.0.0.0/8` range and IPv4-mapped IPv6.
- Detail-panel links are http(s) only.
- Escape clears the search box before closing the detail drawer.
- CI runs on every push (Python 3.11 and 3.12). Ruff floor is `>=0.16.2`.

## 0.5.2 — 2026-08-15

### Added

- Light theme (Settings: System / Dark / Light). Follows `prefers-color-scheme` when set to System.
- Settings page (`#/settings`) with the same knobs as Compose env. Saves persist in the data volume; `PORT_LIGHT_SETTINGS_SOURCE=env` locks the UI.
- `GET`/`PUT /api/settings`, `GET /api/ports/{port}`, `GET`/`PATCH /api/manual-ports`, `GET /api/known-ports/{port}`.
- Guessed access URLs can use `URL_HOST` / `URL_SCHEME`.
- Project icon (favicon, header, README).
- UDP and localhost filter chips; protocol badge on non-TCP cards.
- `/` focuses search; Escape closes the detail panel and modals.
- Dockerfile `HEALTHCHECK` against `/api/health` (no extra packages).
- `ruff` in CI; Dependabot for pip and GitHub Actions.
- GitHub Release notes from `CHANGELOG.md` when a `v*` tag is pushed.
- Unraid Docker template at `deploy/unraid/port-light.xml`.
- More built-in names (Home Assistant, Plex, Immich, Lidarr, Prowlarr 9696, Port-Light 2100, …).
- UI language: English, Simplified Chinese, Traditional Chinese, Japanese (`LOCALE` / Settings). `frontend/locales/` is the source; files share one key tree.

### Changed

- Grid chrome is one sticky header: search in the top row, occupancy counts as the status filter, kind chips and range on the second row. Settings is a gear, not a competing nav tab.
- Language picker is a dropdown: native name on the first line, current UI language on the second.
- Homelab-oriented labels on a few shared ports (3000 Grafana, 5000 Synology DSM, 9000 Portainer HTTP, 8787 Readarr). Override with `custom_ports.json` if you use them for something else.

## 0.5.0 — 2026-08-13

### Added

- Optional HTTP Basic Auth (`AUTH_USER` / `AUTH_PASSWORD`). `/api/health` stays unauthenticated.
- `HIDDEN_UNLOCK_PASSWORD` and the `X-Hidden-Unlock` header. When either auth or this secret is set, hidden ports are omitted from the API until unlocked.
- `GET /api/meta`; `/api/health` reports whether proc, Docker, and the compose dir are available.
- UDP sockets (bound/listening) alongside TCP.
- Bind scope on each port: `public`, `lan`, or `localhost`.
- Host-network container names via `/proc/<pid>/fd` socket inodes (`ExposedPorts` as fallback).
- Compose: nested trees (`COMPOSE_SCAN_DEPTH` / `COMPOSE_SCAN_MAX_FILES`), `include:`, published port ranges, `${VAR:-default}`.
- Detail-panel links: guessed `http(s)://` URLs for access ports, plus Traefik `Host()` and Caddy labels.
- Multi-arch images also pushed to GHCR (`ghcr.io/stepaniah/port-light`).
- CI workflow (`pytest` on push/PR).

### Changed

- Hide-from-grid is a display filter unless server secrets are configured (no client-side password hash).
- Machine selector removed. Multi-host scanning is not implemented.
- Port range changes refetch from the API.
- `custom_ports.json` is cached by mtime.
- Dev Compose file no longer adds `NET_ADMIN` by default.

### Documentation

- English and Chinese README, architecture, deployment, security, contributing, and a short roadmap.
- GitHub issue and pull request templates.

## 0.4.0 — 2026-07-25

### Added

- Copy port number on card click (settings toggle).
- Copy confirmation on the card.
- Product Hunt badge and Ko-fi funding link.

### Changed

- README deployment section for the published Docker Hub image.

## 0.3.0 — 2026-07-22

### Fixed

- Bridge containers read `/host/proc/1/net/tcp` (host PID 1 netns) instead of the container namespace.

## 0.2.0 — 2026-07-22

### Changed

- Left `network_mode: host` for a bridge container plus host `/proc` (nsenter path, replaced in 0.3.0).

## 0.1.0 — 2026-07-21

### Added

- GitHub Actions multi-arch publish to Docker Hub.
- First tagged image `stepaniah/port-light:v0.1.0`.
