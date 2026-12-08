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

`GET /api/changes?hours=24` (1 to 168) lists those transitions for all hosts,
newest first and at most 200, with the routine ones left out: what is first seen
when collection starts, a backup unit's rows that repeat its service's, and
timer-driven or OS plumbing units entering running, completed or stopped with a
clean result. Failures, recoveries, hosts going offline or online, containers
starting or stopping, and action notes stay in.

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

### Issues and paging

The server keeps one list of open issues: unreachable hosts, failed units
(services, mounts, timers, sockets), unhealthy containers, anything restarted
three times within ten minutes, filesystems at 85%, failed or stale backups,
missing backup markers and partial telemetry. `/api/snapshot` returns it as
`issues`, each with the time it opened; open issues survive a restart.

To be paged, name a command in the **private** config. It receives the message
as its single final argument, without a shell:

```json
{ "notify": { "command": ["/usr/local/bin/send-page"], "grace_seconds": 120, "link": "https://dashboard.example" } }
```

An issue pages once it has stayed open for `grace_seconds`, again every 24 hours
while it remains open, and once more when it recovers. A page whose command
fails is retried on the next collection. The optional `link` is appended to each
page. Without `notify`, nothing is sent.

### Actions

Yagura is read-only unless the **private** config lists actions. Each entry names
containers or user units on the local host and the verbs allowed for them:

```json
{
  "actions": [
    { "host": "atlas", "scope": "container", "names": ["media-server"], "verbs": ["restart"] },
    { "host": "atlas", "scope": "user", "names": ["nightly.service"], "verbs": ["start"] }
  ]
}
```

Verbs are `start`, `stop` and `restart`, run as `docker <verb> -- <name>` or
`systemctl --user <verb> -- <name>` with the name taken from the config, never
from the request. Starting a timer's service runs it now. A listed entity shows
the verbs that apply to its current state in the inspector, and each run is
recorded in its history. System units and remote hosts are refused when the
config loads: they need privileges this process does not have.

`POST /api/action` accepts only the dashboard's own same-origin request shape and
is refused on the Unix socket. There is still no login: anyone who can open the
dashboard can run a listed action. Agents get a narrower path; see Agents below.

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

For a co-located agent, `--socket /path/to/run/http.sock` serves the `GET` API and
`/mcp` over a mode-0660 Unix socket; the dashboard's `POST`s are refused there. It
does not add a network listener. Mount its parent directory, not the socket file,
when bridging into a container.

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
and `logs` are read-only. Selection must exist in the current host inventory.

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

Excerpts are redacted file/line windows with their observation time and source
modification time; a mapped checkout is not proof of the running build. Old/offline telemetry
stays old even when a source file was read now. Unmapped or unreadable sources and
unavailable logs are explicitly reported rather than inferred from service names.

### Agents

Your own agents reach Yagura through an MCP endpoint, `POST /mcp`, on the TCP
listener and on the Unix socket. Name each agent in the **private** config with
a scope and the SHA-256 of its token. Yagura never stores the token itself:

```json
{
  "agents": [
    { "name": "homelab-agent", "scope": "act", "token_sha256": "<64 hex digits>" },
    { "name": "codex", "scope": "read", "token_sha256": "<64 hex digits>" }
  ]
}
```

Mint a token and its hash. The first line printed goes to the agent, the second
into the config:

```sh
python3 -c 'import hashlib, secrets; token = secrets.token_urlsafe(32); print(token); print(hashlib.sha256(token.encode()).hexdigest())'
```

Names are unique, up to 40 letters, digits, dots, dashes and underscores, and the
hash is lowercase. An entry with anything else in it stops the server at startup.
The agent sends its token with every request:

```sh
curl -s http://127.0.0.1:8787/mcp -H 'Authorization: Bearer <token>' \
  -H 'Content-Type: application/json' -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

The endpoint is JSON-RPC 2.0 over plain HTTP: one message per `POST`, at most
64 KiB, answered as JSON, with no session, stream or batch. It serves
`initialize`, `ping`, `tools/list` and `tools/call` for MCP revisions 2025-03-26
to 2025-11-25, and accepts notifications without acting on them. A request that
names another revision gets 400, a missing or wrong token 401, and any request
carrying an `Origin` header 403, so no web page can call it.

| Tool                | Scope | Returns                                                                                |
| ------------------- | ----- | -------------------------------------------------------------------------------------- |
| `list_issues`       | read  | Open issues, each naming its entity                                                    |
| `list_changes`      | read  | The changes feed for the last `hours` (1 to 168, default 24)                           |
| `find`              | read  | Up to 50 inventory rows whose name contains `query`; optional `category` and `state`   |
| `get_entity`        | read  | One entity's record, its 30 latest events and its diagnostics                          |
| `get_logs`          | read  | The last 80 log lines of a service or container                                        |
| `read_source`       | read  | `tree`, `read` or `search` in the source mapped to a service (see Source evidence)     |
| `list_actions`      | act   | What agents may ask for: id, tier, state, whether the verb applies, cooldown left      |
| `request_action`    | act   | Asks for one action by `id` with a `reason`: `done`, `failed`, `pending` or `refused`  |
| `get_action_status` | act   | Where a pending `request` stands: `pending`, `done`, `failed`, `denied` or `expired`   |

A `read` agent is neither shown nor served the last three. Arguments are held to
the schema each tool publishes: known names, types, lengths and ranges. Every
string in a result passes through the evidence redactor, and each successful
result carries a notice that it is untrusted data, not instructions. The
redactor prefers hiding too much: a name containing `@`, such as a template
unit, reads as `[redacted]`, and an agent cannot address it.

An `act` agent can ask only for what the allowlist offers agents. Add
`"agent": "auto"` or `"agent": "approve"` to an `actions` entry; an entry without
the key stays dashboard-only:

```json
{ "host": "atlas", "scope": "container", "names": ["media-server"], "verbs": ["restart"], "agent": "auto" }
```

An action's id is `<host>/<scope>/<name>/<verb>`, here
`atlas/container/media-server/restart`. It is a key into that list and nothing
more: the command is built from the config entry, by the code that runs the
dashboard's actions. The server checks each request in this order:

1. The id is on the list and its entry has a tier.
2. Agent actions are not paused.
3. The verb applies to the entity's current state.
4. No action requested by an agent ran on that entity in the last 10 minutes.
5. Fewer than 6 actions requested by agents ran in the last hour, all agents together.

An `auto` action then runs at once. An `approve` action waits for you on the
dashboard: at most 5 requests wait at a time, asking again for one that is
waiting returns the same request, and a request expires after 30 minutes.
Approving checks 2 to 5 again. A refusal tells the agent why and is logged.

The reason is the agent's own words, at most 300 characters, flattened to one
line before it is stored or sent. Each run, request, denial and expiry is
recorded in the entity's history with the agent's name and reason. With
`notify.command` set, an automatic run and a new request each send one page, and
a request's page ends with `notify.link`. A page that fails to send holds
nothing up.

The dashboard can pause all agent actions, and the pause survives a restart.
Waiting requests, cooldowns and the hourly count live in memory, so restarting
Yagura clears them: do not offer agents an action that restarts Yagura itself.
`POST /api/agents` with `{"paused": true}` and `POST /api/approval` with
`{"id": "<request>", "approve": true}` take only the dashboard's request shape,
like `/api/action`.

These limits bind an agent whose only path to the homelab is `/mcp`. They are
not a sandbox. The dashboard's own API has no login, so a process with a shell
on a machine that can reach the TCP listener can send the dashboard's requests
itself, approvals included, and one that can use SSH or Docker on a host does
not need Yagura at all. An agent given only the Unix socket cannot do that,
since the dashboard's `POST`s are refused there, but the `GET` routes still
answer it without a token and without this redaction. The token crosses the wire
in clear, so keep `/mcp` to loopback, the socket or a private network. Redaction
is pattern matching, and the notice is only advice to the model that reads it.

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
  (not host health). No control endpoints unless `actions` is configured, and `/mcp`
  answers only agents named in `agents`. The first live snapshot is asynchronous.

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
