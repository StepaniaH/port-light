# Port management

[← Documentation index](README.md)

The **Manage ports** menu contains Conflicts, Find free ports, Reservations, Port rules, Add port, and Show hidden ports. Setup diagnostics is under **Settings → Advanced**.

## Group projects and services

Use **Group by** beside Sort to switch between individual ports, Compose projects, and services. A consecutive run of four or more ports is collapsed when its status, protocol, conflict state, and rule-violation state match. Open the range to inspect or act on individual ports. Searching a port number shows the matching port directly. Search and sort preferences apply to the underlying port records.

A port declared by multiple projects appears in each applicable group. Project folders distinguish projects with identical display names. When a port has no local Compose file declaration, project and service grouping falls back to Docker `com.docker.compose.project` and `com.docker.compose.service` container labels; remaining rows appear under **Other ports**.

## Review conflicts

Open **Manage ports → Conflicts** or select the **Conflicts** filter chip on the grid. The conflicts page shows local declarations with overlapping binds across services or Compose projects, plus declarations outside an assigned rule. Each entry identifies its project, service, source file, bind address, protocol, and target port. Open the port link for its complete occupancy details.

Choose a rule or enter a range, then select **Suggest replacement**. The result preserves the target, protocol, bind address, and publish mode (such as `mode: host` for Swarm) under service-level `ports`. Replace the selected mapping in the displayed file while keeping its other mappings. This is a reviewable example, not a complete Compose document or an override file. For a range, split the original mapping as needed; for inherited values, edit the declaration that supplies them. Port-Light does not edit Compose files.

Host-network and macvlan/ipvlan listener declarations need changes to the service listener and do not receive a published-port replacement. A suggestion does not reserve a port. Recheck occupancy before starting the service.

## Manage reservations

**Manage ports → Reservations** lists local manual entries and reservations. Filter by machine or expiry type; use Refresh to reload the list after external changes or expiry. New reservations can specify a label, count, range, rule, and duration. Leave the duration blank for a permanent reservation. When `AGENT_TOKEN` is configured, enter it for allocation requests. When both `start` and `rule` are omitted, automatic suggestions and reservations always enforce a lower bound of `>= 1024` so privileged ports are skipped automatically (and return `400` if the upper bound is below `1024`, requiring an explicit `start` or `rule`); `PORT_RANGE_START`–`PORT_RANGE_END` (`1–9999`) still governs the dashboard map, and explicit `start` or `rule` bounds are honored verbatim.

The browser retains its request key before the POST. If the response is lost, reload the page and use **Retry pending request** to reuse the same key and parameters, or select **Discard pending request** to check the server first—recovering release credentials automatically if the reservation had already committed, or confirming before clearing local state when verification fails (offline discard clears only browser state and never cancels an active server reservation). Successful responses retain release tokens in this tab’s session storage. The list API returns no release credentials, so another tab or client cannot release these reservations from this page.

Copy release commands before closing the tab, particularly for permanent reservations. With Basic Auth enabled, add your authentication credentials to the command. Treat copied commands as secrets: anyone with the required authentication and release token can release that reservation. Browser session storage survives reloads but is not a durable credential backup. Use the CLI for reservations that must remain recoverable after closing the browser.

Manual entries continue to use the port detail editor. Rule changes do not move or release existing reservations.

## Configure port rules

Under **Manage ports → Port rules**, create a named inclusive range, such as `development: 20000–29999` or `infrastructure: 10000–19999`. Names contain letters, digits, underscores, and hyphens. Optionally assign Compose project names or relative folder paths (such as `prod/wiki`), separated by commas.

Each project can be assigned to one rule. Ranges may overlap. Unassigned projects are not flagged. Saving an existing name updates its rule. A declaration outside its assigned range remains visible, with a warning on its card and in the conflict list.

Rules apply when explicitly selected for allocation. They do not reserve the whole range, bind sockets, change service configurations, or restrict allocations that omit a rule. **Manage ports → Find free ports** uses the selected numeric range. Settings read-only mode prevents rule edits.

```bash
port-light reserve --rule development --count 2 --ttl 3600 --label wiki-test
```

An explicit `--start` or `--end` must lie inside the rule. CLI and MCP check the server’s `port_rules` capability before using a rule. See [integrations](integrations.md#port-rules) for the API format.
