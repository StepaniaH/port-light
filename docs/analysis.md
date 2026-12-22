# Troubleshooting and BYOK

[← Documentation index](README.md)

Available since v0.8.5. The troubleshooting workspace runs inside the same app and uses the same authentication as the dashboard.

## Workflow

Open the workspace from the toolbar or a local port's detail drawer, then pick known ports, one port, selected ports, or a range. The workspace can:

- Compare host listeners, Docker mappings, and Compose declarations for the selected ports to flag configuration conflicts, mapping mismatches, and suggested checks.
- Show observed occupancy changes over 1, 6, or 24 hours.
- Save immutable reports, export them as JSON, and compare a fresh scan against a saved report (highlighting remaining, new, and unchecked issues).

Adjusting capture inputs keeps the previous result visible until you run a new check; pending inputs survive a visit to Settings, and **Restore checked conditions** reverts to the result's scope, protocol, and time window. Mapping findings list affected ports first with related project ports under supporting details. Saved reports record their save timestamp and any model used.

The workspace inspects the local instance only (open a peer directly to inspect its ports) and keeps TCP and UDP separate. Scanning, captures, saving, and rechecks never call an AI model. CLI and MCP setup stays under **Settings → Automation**.

## Optional AI

### Connections and providers

In **Settings → AI**, configure up to 16 connections across built-in **OpenAI**, **DeepSeek**, and **OpenCode Go** adapters, or **Custom (OpenAI compatible)** with your own HTTP(S) base URL and model ID.

- URLs reject embedded credentials, query parameters, and fragments; pasting a full `/chat/completions` URL normalizes to its base URL. Changing a saved URL requires re-entering the API key so a key is never redirected silently.
- The first saved connection becomes active automatically; adding or testing another connection does not change the active choice. Select a connection's radio button to make it active, or edit/test/delete each connection independently (deleting the active connection clears selection). Existing single-connection settings migrate with their key intact.
- **Test connection** checks the active form or a saved connection with a small fixed prompt (potentially billed by the provider) without saving, sending port evidence, or forwarding browser cookies. A small test can succeed even when a reasoning model spends its token budget on internal reasoning; full analysis still requires a complete, valid conclusion.

All adapters use the Chat Completions protocol (not OpenAI Responses or Anthropic Messages):

- **OpenAI**: `max_completion_tokens`, JSON-object output, `store: false`.
- **DeepSeek**: `max_tokens`, JSON-object output.
- **OpenCode Go**: `max_tokens`, no JSON mode, `x-opencode-session` per attempt; `deepseek-v4.1-flash` also sets `reasoning_effort: none` so the output budget stays available for the answer. Check OpenCode Go's coding-agent usage terms before configuring it.
- **Custom**: defaults to `max_tokens` without JSON mode; expand **API options** to select `max_completion_tokens` or JSON-object output.

### Confirmation, billing, and model behavior

Before each model call, the workbench shows the saved provider URL and exact selected payload for explicit confirmation. Requests go directly from the Hub to the provider, bill to your API key, and are never retried automatically (a timed-out request may already have been billed upstream). Changing the active connection requires reconfirmation.

The model returns a concise explanation in the active UI language linked to captured evidence (including ordinary observations when no rule flags a problem) and may order existing checks, whose relationship to each problem comes from captured rules. Internal source pointers are stripped from model input, and the `public` bind category is sent as `wildcard_or_global_address` so it is not confused with verified external reachability (saved source observations retain original values). The model cannot run commands, change services, or certify application health. Empty, invalid, or incomplete model responses fail cleanly; after a failure or cancellation, you can save the capture or run **Run check again** for fresh data.

### Environment configuration and proxy

For request-scoped API calls (without storing a key in the UI), operators may configure a custom endpoint via environment variables:

| Environment variable | Meaning |
| --- | --- |
| `PORT_LIGHT_BYOK_BASE_URL` | HTTP(S) API base URL (`/chat/completions` is appended; no credentials, query, or fragment). |
| `PORT_LIGHT_BYOK_NAME` | Optional display name. |
| `PORT_LIGHT_BYOK_TOKEN_PARAMETER` | `max_tokens` (default) or `max_completion_tokens`. |
| `PORT_LIGHT_BYOK_JSON_MODE` | `1` to request JSON-object output; default `0`. |

Saved connections use their own stored address and options, while earlier saved custom profiles need an address and new key entry (preset profiles remain compatible). `PORT_LIGHT_SETTINGS_SOURCE=env` makes AI settings read-only. A malformed endpoint disables only the analysis workspace while leaving the dashboard running.

Provider requests never follow redirects. Direct Hub launches ignore ambient `HTTP_PROXY`, `HTTPS_PROXY`, and `ALL_PROXY` and pin locally validated socket addresses; set `PORT_LIGHT_AI_PROXY` to an HTTP(S) proxy URL (keeping proxy credentials in the server environment) when egress must go through a proxy, which delegates hostname resolution and egress policy to that proxy. In local development, `scripts/dev.py serve` forwards an existing HTTP(S) `HTTPS_PROXY` or `HTTP_PROXY` (including lowercase names) unless `PORT_LIGHT_AI_PROXY` is already set (set `PORT_LIGHT_AI_PROXY=""` to connect directly).

## Storage and access

Data is stored under `PORT_LIGHT_DATA_DIR/analysis`:

- `byok/profile.json`: saved connections and active selection (`0700` directory, `0600` file). Keys are not application-encrypted — protect the data volume and backups. The API never returns full or partial keys.
- `state/analysis.sqlite3`: saved reports and bounded job receipts. Reports survive restarts and are scoped to their browser session (`Max-Age` 90 days, refreshed on capture or recheck); clearing the cookie or switching browsers loses UI access, so export reports you need to keep permanently.

Basic Auth, hidden-port protection, and same-origin mutation checks apply throughout. Custom provider URLs reject cloud metadata, link-local, unspecified, and multicast addresses plus Port-Light's own loopback port, and connection tests require writable settings. Run one application worker per data directory.

## Limits and failure behavior

- **Captures**: up to 1,024 port numbers (2,048 TCP/UDP facts); oversized scopes are rejected rather than truncated. Temporary captures hold up to 32 entries in memory (evicting the oldest non-running entry when full) and expire 10 minutes after creation or completion of an AI attempt (cleaned up every 30 seconds).
- **Saved reports**: up to 128 reports, 2 MiB each, 32 MiB total; reaching the count or byte cap evicts the oldest saved report automatically, while oversized single reports are rejected. Corrupt databases are preserved and storage failures never stop port scanning.
- **AI payload**: up to 12 captured problems, 32 port/protocol states, and 32 KiB of sanitized evidence (omitted items are disclosed in the preview). Service names, raw addresses, URLs, paths, labels, and keys are excluded from the evidence payload; the provider still receives your API key and sees the Hub's network address.

## HTTP API

All paths below are relative to `/analysis/api` and inherit dashboard Basic Auth. Keep the `HttpOnly`, `SameSite=Strict` session cookie scoped to `/analysis` to access captures and reports. Mutating calls require `X-Port-Light-Analysis: 1` and same-origin validation; hidden resources also require the current `X-Hidden-Unlock` header.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/settings` | Read saved connections and active selection without API keys. |
| POST | `/settings/ai/connections` | Add a connection. |
| PUT / DELETE | `/settings/ai/connections/{id}` | Edit or delete one connection with its current `config_revision`. |
| POST | `/settings/ai/active` | Select a saved `profile_id` with its current `config_revision`. |
| PUT / DELETE | `/settings/ai` | Legacy API: edit the active connection or clear all connections. |
| POST | `/settings/ai/test` | Test a saved or draft connection with explicit billing consent (requires writable settings). |
| GET | `/workbench/options` | Read available scopes and limits. |
| POST | `/workbench/captures` | Capture observations and suggested checks. |
| GET | `/workbench/captures/{id}` | Read a capture and its current status. |
| POST | `/workbench/captures/{id}/ai` | Start one explicitly confirmed model request. |
| POST | `/workbench/captures/{id}/cancel` | Cancel an attempt. |
| GET / POST / DELETE | `/workbench/reports` | List, save, or clear the current session's workbench reports. |
| GET / DELETE | `/workbench/reports/{id}` | Read or delete a saved report. |
| GET | `/workbench/reports/{id}/export` | Download a saved report as JSON. |
| POST | `/workbench/rechecks` | Compare new observations with a saved report. |

Legacy single-port reports remain readable, exportable, and deletable for their owning session via `GET /reports`, `DELETE /reports`, `GET /reports/{id}`, `GET /reports/{id}/export`, and `DELETE /reports/{id}`.

Resubmitting the same attempt does not trigger a second provider request. Every capture and report read rechecks the requesting session and current port access — saving a report never grants access to hidden ports.
