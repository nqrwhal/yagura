# Yagura

Read-only homelab observability. Yagura (櫓) means a castle watchtower.

Containers, system services, schedules, backup evidence, and filesystems across
Linux hosts. Collection uses SSH; no per-host agent is required.

## Demo

Requires **Python 3.10+**. No dependencies, build step, or API key.

```sh
git clone https://github.com/nqrwhal/yagura.git
cd yagura
python3 -m homelab.server --demo
# Open http://127.0.0.1:8787
```

Demo mode uses **entirely synthetic fixtures**, not redacted production data.
It works without Docker, systemd, or SSH. An optional container runs the same demo:

```sh
docker build -t yagura .
docker run --rm -p 127.0.0.1:8787:8787 yagura
```

## What it shows

| View      | Data                                                                               |
| --------- | ---------------------------------------------------------------------------------- |
| Overview  | Host reachability, load, memory, failed services, capacity warnings                |
| Topology  | Ingress, Compose stacks, network links, storage and backup relationships            |
| Services  | All loaded system/user services and all Docker containers; search, filter, details |
| Schedules | Systemd timer last/next activations and active user/system cron entries            |
| Backups   | Matching systemd unit results and optional backup artifact recency                 |
| Storage   | Mounted filesystem usage, available space, and warnings at 85%                     |

Click a host or inventory row for details. Runtime diagnostics include selected
systemd result/exit codes, restart counters, timestamps, dependencies, and Docker
health/OOM state, network namespaces, published ports, networks and non-sensitive
mounts. The inventory omits commands, logs and environment variables; the opt-in
evidence reader described below provides bounded redacted logs and source.

The topology groups Compose projects automatically. Optional private `topology`
configuration can define `stacks`, `ingress`, `links`, `disks`, `storage_aliases`,
`storage_edges` and `protection` relationships. Stack rules match host IDs and
Compose projects, service names or prefixes. Link rules name inventoried host
interfaces and optional expected speed/MTU. Explicit configuration describes
relationships; observed state still comes from host telemetry. Keep actual host
names, mount paths, endpoints and service mappings in private configuration.
The synthetic demo includes example links and storage relationships.

Live deployments record state transitions for seven days and load/memory samples
for one day in SQLite under `data/` (`--data-dir` overrides it). History starts
when collection starts; it is not a historical journal import. Demo history is
synthetic and does not create a database.

Stopped services are **not** automatically failures. A host losing connectivity
keeps its last successful inventory, visibly marked **last known**. Missing
permissions surface as partial coverage rather than an empty green dashboard.

## Connect your hosts

```sh
mkdir -p ~/.config/yagura
cp config.example.json ~/.config/yagura/config.json
# Edit this PRIVATE copy with your own hosts and paths.
python3 -m homelab.server --config ~/.config/yagura/config.json
```

Each host needs Python 3 and a Linux `/proc` filesystem. Remote hosts use the
launching user's existing OpenSSH configuration and keys. Verify their host keys
and test `ssh your-host python3 --version` first. Yagura uses `BatchMode=yes` and
`StrictHostKeyChecking=yes`; it never accepts unknown host keys or prompts for passwords.

Use `local: true` for the machine running Yagura, or `ssh: "user@host"` / an SSH
config alias for a remote machine. Set `collector.scopes` to `["system"]` where no
user systemd session is available. Host IDs must be unique. Refresh defaults to
30 seconds (minimum collection interval: 10 seconds); hosts collect concurrently.
The Refresh button fetches the latest cached snapshot, not a new remote command.

UI branding (name and wordmark) lives in `branding.json`.
Private deployments can override those fields with `branding` in their config.

The configured account sees only what it can already read. Container visibility
requires existing Docker access; system service visibility does not require root.
No sudo commands or Docker socket mounts are added by this project. Membership
in the Docker group is effectively root access; do not grant it casually just
for monitoring. Docker installed without daemon access is reported as unavailable.

### Backup signals, not false reassurance

Services matching `collector.backup_pattern` (default:
`backup|restic|offsite|rclone`) appear in Backups. A successful exit only describes
the unit's result. It does **not** prove data completeness, an off-site copy, or
restorability. Container backups appear in Services; configure an artifact for
recency if the container itself cannot expose a completed-run timestamp.

Optional `backup_artifacts` check `stat()` on a configured file and compare its
modification time with `max_age_hours`. Point to an actual completed archive or
success marker, not a directory or credential file. Missing/inaccessible files
are unknown, old files are stale. Yagura never reads artifact contents or
unlocks, prunes, starts, or modifies a backup repository.

For measured storage, map systemd unit names in `collector.backups`:

```json
{
  "backups": {
    "example-backup.service": {
      "storage_paths": ["/path/to/backup"],
      "storage_label": "Replica"
    }
  }
}
```

Configured paths are measured with `du -sk` every 15 minutes. A size is the
allocated space visible to that host, not logical archive size or off-site
integrity. Permission errors and unavailable mounts remain unmeasured. Keep
credentials and private paths in your private configuration, not this repository.

Private config can attach purpose/context to rows with
`annotations.services`, `annotations.backups`, `annotations.schedules`, and
`annotations.disks`, each keyed by entity name or mount. Optional annotation
fields are `purpose`, `owner`, and `repository` (HTTP/HTTPS only).
Ask can additionally use `origin`, `normalLifecycle`, `runbook`, `notes`, and
`reviewedAt`. These are private free-text notes, not paths to read or commands
to execute. If purpose is missing, Ask must say so rather than invent intent.

For a co-located agent, `--socket /path/to/run/http.sock` exposes the same
read-only API over a mode-0660 Unix socket. It does not add a network listener.
Mount its parent directory, not the socket file, when bridging into a container.

### Ask

Hosts, stacks and inventory rows have optional **Ask** context: click once, then ask follow-up
questions. Evidence buttons open the existing Summary, Runtime, or History view.
The synthetic demo returns explicitly labeled fixture answers without any model
call. Live Ask stays hidden until its server-side bridge is configured.

Configure the [homelab-agent Ask runner](https://github.com/nqrwhal/homelab-agent)
with the Yagura Unix socket and a dedicated `ASK_TOKEN` (not its internal control
token). Add this to your **private** Yagura config:

```json
{
  "ask": {
    "url": "http://127.0.0.1:8768/api/v1/homelab/ask",
    "token_env": "YAGURA_ASK_TOKEN"
  }
}
```

Set `YAGURA_ASK_TOKEN` to that same dedicated token in the Yagura process
environment (for systemd, use a mode-0600 private `EnvironmentFile` drop-in).
Provider keys belong only to homelab-agent. The browser receives neither token.
The fixed endpoint must be HTTPS, or HTTP on loopback; redirects are rejected.
Restart Yagura after changing environment variables.

`POST /api/ask` validates inventory selection, JSON, origin, a same-site HttpOnly
viewer cookie, and a custom header. The proxy derives the agent conversation ID
from viewer + selection + conversation using a process-local HMAC secret. Closing a
service cancels the browser request and reopening starts a new conversation;
in-flight backend work is bounded by its deadline. No Ask history is written to
the Yagura database. Keep the deployment behind its existing private access layer.

The agent shares sanitized topology and inventory telemetry, source, unit configuration,
recent logs and private context notes with the configured model only when asked.
It has no action tools. Free-text source, logs, notes and questions still need care:
pattern redaction cannot identify every
possible secret. Answers are plain text; model-supplied HTML and URLs are never
rendered as markup or links. Freshness comes from telemetry, not model claims.

### Source evidence

Source is opt-in per host. Put explicit service mappings in the **private** config,
not in annotations (annotations are included in inventory responses):

```json
{
  "source_mappings": {
    "user:worker.service": {
      "root": "/srv/worker",
      "entrypoints": ["README.md", "src/main.ts"]
    },
    "container:worker": {
      "root": "/srv/worker",
      "entrypoints": ["src/main.ts"]
    }
  },
  "source_roots": ["/srv/another-reviewed-repo"]
}
```

`source_mappings` keys are exact `scope:name` inventory identities. Alternatively,
`source_roots` approves repositories for discovery from a systemd WorkingDirectory
or Docker Compose working-directory label. No match means no source access; there
is no home-directory scan or fallback to arbitrary paths. For remote hosts the same
standalone reader runs over the existing strict SSH connection, on that host.

`GET /api/evidence?host=atlas&category=services&name=worker.service&scope=user&action=context`
reads a compact entrypoint bundle, redacted unit and selected journal/container tail.
Actions `tree`, `read` (`path`, optional `start`), `search` (`query`, literal, not regex;
optional file/directory `path` and line `start` for continuation)
and `logs` are read-only. Selection must exist in the current host inventory. Ask's
sidecar still mounts only the dashboard socket, **not the host filesystem**.

Source reads reject traversal, symlink components, hardlinks, non-regular files,
hidden/secret/data/dependency directories, environment files and non-source formats.
Windows are at most 100 lines/10,000 characters; files at most 256 KB, catalogs 400
files/2,000 directory entries, searches 1 MB/eight excerpts.
Search can return multiple non-overlapping windows from a file, so a helper's
definition does not hide its callers. Ordinary URLs and diagnostic paths are
preserved; recognized credentials, credential-bearing URL components and sensitive
files are filtered rather than replacing every host/path with an alias.
Process reads bound both time and pipe bytes. Unit environment and launch arguments are omitted. Reviewed
repositories must not contain unrecognized embedded credentials: redaction is
defense in depth, not a substitute for choosing appropriate roots.

Citations carry server-created IDs and redacted file/line excerpts, expandable in
Ask without external URLs. They include observation time and source modification
time; a mapped checkout is not proof of the running build. Old/offline telemetry
stays old even when a source file was read now. Unmapped or unreadable sources and
unavailable logs are explicitly reported rather than inferred from service names.

## Run continuously

Copy the project to `~/yagura`, keep configuration outside the checkout, then:

```sh
mkdir -p ~/.config/systemd/user
cp deploy/yagura.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now yagura.service
```

The sample binds to **loopback only**. Keep it that way and use a private-network
reverse proxy (for example Tailscale Serve), or a reverse proxy with authentication.
There is no built-in login. Do not expose the live endpoint to the public internet:
inventory contains hostnames, mount points, and service names. `--bind` is explicit
for deployments where another layer controls access. Enable user lingering through
your system administrator if the service must survive logout.

Stop: `systemctl --user disable --now yagura.service`.
Resume: `systemctl --user enable --now yagura.service`.

## Architecture

```text
Browser ── same-origin GET ── Python HTTP server ── cached snapshot
                                     │                  ▲
                              background poll           │
                                     ├── local collector┤
                                     └── SSH → python3 ─┘
```

- **Backend:** Python standard library, bounded command timeouts, concurrent hosts.
- **Frontend:** dependency-free JavaScript, responsive CSS, semantic HTML.
- **Collection:** allowlisted read-only `systemctl`, `docker ps`, `df`, `/proc`,
  and cron metadata. SSH sends the collector over stdin; no remote installation.
- **Privacy:** no logs, environment variables, unit command lines, cron commands,
  or credentials are collected. No telemetry, third-party scripts, fonts, or CDNs.
- **API:** `GET /api/snapshot` serves cached JSON; `/healthz` checks server liveness
  (not host health). No control endpoints. The first live snapshot is asynchronous.

### Deliberate limits

This is a point-in-time inventory, not Prometheus, a backup verifier, or an
orchestrator. Load is the Linux one-minute load average, **not CPU utilization**.
Systemd lists loaded service units, not every uninstalled or unloaded unit file.
Timer JSON requires a reasonably recent systemd; unsupported capabilities are
reported. Cron last/next run times are not inferred. Root-owned user crontabs and
periodic `/etc/cron.daily` script contents are not inspected. Filesystem views
can overlap (for example a pooled mount and its members), so Yagura never sums
them into a misleading fleet storage total. NFS mounts can take time to respond;
collection times out instead of blocking the UI. Full snapshots live in memory;
observed transitions and metric samples persist in SQLite. Keep configuration
trusted: it selects SSH destinations and paths.

## Develop

```sh
python3 -m unittest discover -s tests -v
python3 -m compileall -q homelab
node --check web/app.js
```

CI runs those checks on every push and pull request. The server listens only on
localhost by default; the synthetic demo is the safe way to share screenshots.

## License

MIT
