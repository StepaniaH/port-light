# Deployment

[← Documentation index](README.md)

Published image: [`stepaniah/port-light`](https://hub.docker.com/r/stepaniah/port-light) (Docker Hub) and `ghcr.io/stepaniah/port-light` (GHCR, tagged releases).

| Tag | Meaning |
|-----|---------|
| `v0.9.3` (and other `v*`) | Release built from that git tag |
| `latest` | Most recently published version image |

The Release workflow publishes version and `latest` tags only after the tagged commit passes CI on `main`. Manual branch builds no longer update the legacy `dev` image tag; use a version tag or build from source for development.

Pin a version tag or digest for reproducible deployments.

## Docker Compose (image)

```yaml
services:
  port-light:
    image: stepaniah/port-light:v0.9.3
    container_name: port-light
    restart: unless-stopped
    ports:
      - "2100:2100"
    volumes:
      - /path/to/your/compose-stacks:/compose:ro
      - /var/run/docker.sock:/var/run/docker.sock:ro
      - /proc:/host/proc:ro
      - ./data:/data
    environment:
      COMPOSE_SCAN_DIR: /compose
      # AUTH_USER: admin
      # AUTH_PASSWORD: change-me
      # HIDDEN_UNLOCK_PASSWORD: change-me-too
```

The image includes a `HEALTHCHECK` on `GET /api/health`. Compose does not need a duplicate unless you want different intervals.

Create `./data` first if you run the container as a non-root `user:` so the bind mount is writable.

When a non-root container reads `/var/run/docker.sock`, add the socket's numeric host GID as a supplementary group. Find it with `stat -c '%g' /var/run/docker.sock`, record it as `DOCKER_SOCKET_GID` in your `.env`, then add `group_add: ["${DOCKER_SOCKET_GID}"]` to the Port-Light service. The number is host-specific. A read-only socket mount neither grants Unix socket access nor restricts Docker API calls; use a socket proxy to restrict API access.

After changing `user`, `group_add`, mounts, or environment variables, use `docker compose up -d port-light` to recreate the service. `docker compose restart` does not apply these changes. For persistent occupancy warnings after an upgrade, see the [troubleshooting and upgrade guide](troubleshooting.md#occupancy-scan-warning).

Do **not** add `cap_add: NET_ADMIN` unless you are on the bare-metal `ss` path. The usual `/host/proc` mount already fills process names via socket inodes.

## Docker run

```bash
docker run -d \
  --name port-light \
  --restart unless-stopped \
  -p 2100:2100 \
  -v /var/run/docker.sock:/var/run/docker.sock:ro \
  -v /proc:/host/proc:ro \
  -v /path/to/your/compose-stacks:/compose:ro \
  -v port-light-data:/data \
  -e COMPOSE_SCAN_DIR=/compose \
  stepaniah/port-light:v0.9.3
```

## Build from this repo

The `docker-compose.yml` at the repo root **builds from source**. It is for development.

```bash
git clone https://github.com/StepaniaH/port-light.git
cd port-light
cp .env.example .env   # set COMPOSE_SCAN_DIR to your stacks
mkdir -p data
docker compose up -d --build
```

Root `docker-compose.yml` also bind-mounts `./custom_ports.json`. Create that **file** before the first `up`, or remove the volume line. A missing path becomes a directory and YAML load fails.

## Docker socket proxy

Mounting `docker.sock` into a container that serves a web UI is the main risk. A dedicated proxy can expose only `GET` on containers/images.

Example using `tecnativa/docker-socket-proxy` (adjust the allow-list to what you need):

```yaml
services:
  socket-proxy:
    image: tecnativa/docker-socket-proxy:latest
    restart: unless-stopped
    environment:
      CONTAINERS: 1
      POST: 0
      ALLOW_RESTARTS: 0
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock:ro
    networks:
      - internal

  port-light:
    image: stepaniah/port-light:v0.9.3
    restart: unless-stopped
    ports:
      - "2100:2100"
    environment:
      DOCKER_HOST: tcp://socket-proxy:2375
      COMPOSE_SCAN_DIR: /compose
    volumes:
      - /path/to/your/compose-stacks:/compose:ro
      - /proc:/host/proc:ro
      - ./data:/data
    networks:
      - internal
      - default

networks:
  internal:
    internal: true
```

Port-Light uses the official Docker SDK `from_env()`, so `DOCKER_HOST` is honored. Keep the proxy on an internal network; do not publish `2375`.

## Reverse proxy

If `AUTH_USER` / `AUTH_PASSWORD` are unset, the proxy must be the gate (VPN, SSO, basic auth, or bind to localhost / LAN only).

Caddy example:

```
port.home.arpa {
    reverse_proxy localhost:2100
}
```

`/api/health` is always unauthenticated so Docker can healthcheck the container.

## Unraid

Port-Light is listed in [Unraid Community Applications](https://ca.unraid.net/apps/port-light-1avxhcx0ugtgml). Open **Apps** on your Unraid server, search for `port-light`, and install the entry from **StepaniaH's Repository**. The [Unraid guide](../deploy/unraid/README.md) covers installation, authentication, and upgrades.

The template enables host-listener and Docker scanning by default (`PORT_LIGHT_SCANNERS=listen,docker`). Compose files are optional.

Required mappings:

- `/var/run/docker.sock` → `/var/run/docker.sock` (read-only)
- `/proc` → `/host/proc` (read-only). This is the Unraid host proc; the grid is empty without it in a bridge container.
- Appdata → `/data` (read-write)

To scan Compose projects, map their host directory to `/compose` read-only and enable Compose in **Settings → Machines & scanning**. Saved scanner choices override the environment default.

The template omits `AUTH_USER` and `AUTH_PASSWORD`. To enable Basic Auth, add both as non-empty variables and mask the password. To disable it, remove both entries instead of leaving them blank. Use unauthenticated access only on a trusted network or behind an authenticated proxy.

Use a `v*` tag, not `latest`, and keep privileged mode off. Upgrading a pinned installation requires changing its **Repository** tag; refreshing the public template does not migrate existing container settings. Follow the [upgrade and backup procedure](../deploy/unraid/README.md#upgrades-and-existing-installations) and [installation checks](../deploy/unraid/TESTING.md).

The template source is [`deploy/unraid/port-light.xml`](../deploy/unraid/port-light.xml). For manual installation or testing template changes, follow the [local template instructions](../deploy/unraid/TESTING.md#load-a-local-template).

## Podman

The app uses the Docker SDK `from_env()`. Podman’s API socket is usually enough:

```bash
# Rootful
podman run -d --name port-light --restart unless-stopped \
  -p 2100:2100 \
  -v /run/podman/podman.sock:/var/run/docker.sock:ro \
  -v /proc:/host/proc:ro \
  -v /path/to/your/compose-stacks:/compose:ro \
  -v port-light-data:/data \
  -e COMPOSE_SCAN_DIR=/compose \
  docker.io/stepaniah/port-light:v0.9.3
```

Rootless socket is typically `$XDG_RUNTIME_DIR/podman/podman.sock`. SELinux hosts often need `:z` (or `:Z`) on the volume flags.

Limitations:

- `/host/proc/1/net/tcp` is the **host init netns**. In a rootless container that may not be the ports you care about.
- Host-network inode matching assumes Linux `/proc/<pid>/fd` as Docker presents it.
- Compose scan is just files on disk; that part does not need a socket.

If a Quadlet or rootless snippet works on your machine, open an issue or PR with the exact unit.

## Health

`GET /api/health` always responds to liveness probes without Basic Auth or port data. `status` is `ok` or `degraded`; `occupancy` includes `initialized`, `ready`, `scan_age_seconds`, and per-source states (`ok`, `failed`, `disabled`). The existing `scanners` flags reflect completed observations, so health does not contact Docker. Container healthchecks test HTTP availability; consumers that require usable occupancy must also check `occupancy.ready`.

For an interactive setup check, open `#/doctor`. It combines current snapshot state with settings storage, host-listener trust, Docker access, and Compose mount checks without starting another scan. The page can copy or download an allowlisted diagnostic report; see [Troubleshooting](troubleshooting.md#run-setup--doctor-first).

All three sources are enabled by default. If this deployment intentionally has no Docker or Compose source, select only those in use in Settings → Machines & scanning or set `PORT_LIGHT_SCANNERS=listen` on a native host. Unavailable enabled sources are failures, never empty successful scans. Free-port planning, suggestions, and batch reservations return `503` until enabled sources recover. Disabling a source means its occupancy is not checked.

`PORT_LIGHT_SCAN_TIMEOUT_S` bounds waiting for a background refresh (default 10 seconds, range 1–60). Timed-out scans retain old data and cannot publish a late result. A stuck filesystem call cannot be forcibly interrupted; its worker slot remains occupied until it exits, keeping thread usage bounded. Restore the mount/daemon or restart the service if it stays blocked.

If `port_light.json` becomes unreadable or invalid, fix its permissions or restore a valid backup. Port-Light preserves the original file and returns `503` for affected operations. It does not rename it and initialize an empty replacement.

## Settings (Compose and Web UI)

Non-secret options (theme, language, range, refresh, local machine name, scanner selection, Compose discovery, `URL_HOST`, …) can be set as environment variables **or** on the Settings page (`#/settings`). See the [configuration reference](configuration.md) for every environment variable, default, and privacy note. Changes save automatically into `/data/port_light.json`; only changed fields are written. To remove a saved override and restore its environment/default value, send `null` for that field to `PUT /api/settings`. Mounts, socket permissions, absolute paths, and secrets remain deployment-only.

To keep GitOps / Compose as the only source:

```yaml
environment:
  PORT_LIGHT_SETTINGS_SOURCE: env
  THEME_MODE: dark
  LOCALE: en
  URL_HOST: nas.lan
```

Other machines: add them on Settings → Machines & scanning, or set `PORT_LIGHT_PEERS` (JSON) when the source is `env`. Each peer still runs its own Port-Light; this instance only pulls occupancy JSON. Keep those URLs on LAN or Tailscale.

Up to 32 peers are supported. Choose the multi-machine layout under Settings → Appearance → Cards: waterfall displays all machines, while tabs display one at a time. The refresh slider under Occupancy offers 5-second to 5-minute intervals with advisory peer capacities. Intervals of 30 seconds or more reach the 32-peer limit; longer intervals reduce polling traffic, not the limit. Local event notifications update only the hub; peers refresh on the selected interval or an explicit refresh.

Local and peer descriptions are optional plain-text notes of up to 120 characters. They are visible to dashboard/API users; do not include secrets.

This instance fetches those URLs; the browser does not. From the default Docker bridge, Tailscale `100.x` (or MagicDNS) is often unreachable because the container does not have the host's Tailscale interface. Use a LAN IP, or run the hub with `network_mode: host`. Peers can stay on bridge.

Paths (`COMPOSE_SCAN_DIR`) and secrets (`AUTH_*`, `HIDDEN_UNLOCK_PASSWORD`) cannot be stored from the UI.

Optional supporter recognition: set `PORT_LIGHT_SUPPORTER_KEY` (an offline Ed25519 `PL1.…` key) or paste it under **Settings → Supporter Key** to display the supporter nameplate and plaque. Verification runs locally with zero outbound requests; set `PORT_LIGHT_SUPPORTER_SHOW_HEADER=false` (or toggle it in Settings) to keep the top bar plain while keeping the plaque active.

Interactive API docs: `http://localhost:2100/docs`.
