"""Synthetic fixtures only. Never generate a demo by redacting a real host."""
import time
from .topology import build_topology


def snapshot():
    now = time.time()
    hosts = []
    atlas_services = [
        {"name": "homepage", "description": "ghcrio/gethomepage/homepage:latest", "kind": "docker", "scope": "container",
         "state": "running", "detail": "Up 12 days (healthy)", "enabled": "—", "result": "", "since": "12 days",
         "plumbing": False, "project": "homepage", "composeService": "homepage", "health": "healthy",
         "networks": ["proxy_net"], "networkMode": "proxy_net", "ports": ["3000->3000/tcp"],
         "mounts": [{"source": "/data/homepage/config", "destination": "/app/config", "rw": True, "type": "bind"}],
         "annotation": {"purpose": "Internal homelab bookmark and status landing page."}},
        {"name": "media-server", "description": "jellyfin/jellyfin:latest", "kind": "docker", "scope": "container",
         "state": "running", "detail": "Up 12 days (healthy)", "enabled": "—", "result": "", "since": "12 days",
         "plumbing": False, "project": "media", "composeService": "media-server", "health": "healthy",
         "networks": ["media_net"], "networkMode": "media_net", "ports": ["8096->8096/tcp"],
         "mounts": [{"source": "/mnt/nas/media", "destination": "/media", "rw": False, "type": "bind"}],
         "annotation": {"purpose": "Streams synthetic home video and music catalog."}},
        {"name": "downloader", "description": "example/downloader:latest", "kind": "docker", "scope": "container",
         "state": "running", "detail": "Up 12 days", "enabled": "—", "result": "", "since": "12 days",
         "plumbing": False, "project": "media", "composeService": "downloader",
         "networks": [], "networkMode": "container:vpn-gateway", "ports": [],
         "mounts": [{"source": "/mnt/nas/media/downloads", "destination": "/downloads", "rw": True, "type": "bind"}]},
        {"name": "vpn-gateway", "description": "qmcgaw/gluetun:latest", "kind": "docker", "scope": "container",
         "state": "running", "detail": "Up 12 days (healthy)", "enabled": "—", "result": "", "since": "12 days",
         "plumbing": False, "project": "media", "composeService": "vpn-gateway", "health": "healthy",
         "networks": ["media_net"], "networkMode": "media_net", "ports": ["127.0.0.1:8080->8080/tcp"], "mounts": []},
        {"name": "paperless", "description": "ghcr.io/paperless-ngx/paperless-ngx:latest", "kind": "docker", "scope": "container",
         "state": "running", "detail": "Up 12 days (healthy)", "enabled": "—", "result": "", "since": "12 days",
         "plumbing": False, "project": "docs", "composeService": "paperless", "health": "healthy",
         "networks": ["docs_net"], "networkMode": "docs_net", "ports": ["8000->8000/tcp"],
         "mounts": [{"source": "/data/paperless/media", "destination": "/usr/src/paperless/media", "rw": True, "type": "bind"}]},
        {"name": "postgres", "description": "postgres:16-alpine", "kind": "docker", "scope": "container",
         "state": "running", "detail": "Up 12 days (healthy)", "enabled": "—", "result": "", "since": "12 days",
         "plumbing": False, "project": "docs", "composeService": "postgres", "health": "healthy",
         "networks": ["docs_net"], "networkMode": "docs_net", "ports": [],
         "mounts": [{"source": "/data/paperless/pgdata", "destination": "/var/lib/postgresql/data", "rw": True, "type": "bind"}]},
        {"name": "minecraft", "description": "itzg/minecraft-server:java21", "kind": "docker", "scope": "container",
         "state": "stopped", "detail": "Exited (0) 3 days ago", "enabled": "—", "result": "", "since": "3 days",
         "plumbing": False, "project": "games", "composeService": "mc",
         "networks": ["games_net"], "networkMode": "games_net", "ports": [], "mounts": []},
        {"name": "daily-backup.service", "description": "Daily encrypted backup", "kind": "systemd", "scope": "system",
         "state": "stopped", "detail": "dead", "enabled": "enabled", "result": "success", "since": "12 days", "plumbing": False},
        {"name": "offsite-sync.service", "description": "Off-site replication", "kind": "systemd", "scope": "system",
         "state": "failed", "detail": "failed", "enabled": "enabled", "result": "exit-code", "since": "2 hours", "plumbing": False},
        {"name": "tailscaled.service", "description": "Private network", "kind": "systemd", "scope": "system",
         "state": "running", "detail": "running", "enabled": "enabled", "result": "success", "since": "12 days", "plumbing": False},
        {"name": "systemd-journald.service", "description": "Journal Logging Service", "kind": "systemd", "scope": "system",
         "state": "running", "detail": "running", "enabled": "static", "result": "success", "since": "12 days", "plumbing": True},
    ]
    vault_services = [
        {"name": "nfs-server.service", "description": "Network file sharing", "kind": "systemd", "scope": "system",
         "state": "running", "detail": "exited", "enabled": "enabled", "result": "success", "since": "12 days", "plumbing": False},
        {"name": "snapshot.service", "description": "Filesystem snapshots", "kind": "systemd", "scope": "system",
         "state": "stopped", "detail": "dead", "enabled": "enabled", "result": "success", "since": "12 days", "plumbing": False},
        {"name": "smartd.service", "description": "Disk health monitor", "kind": "systemd", "scope": "system",
         "state": "running", "detail": "running", "enabled": "enabled", "result": "success", "since": "12 days", "plumbing": False},
    ]
    for index, name in enumerate(["atlas", "vault"]):
        services = atlas_services if index == 0 else vault_services
        hosts.append({
            "id": name, "name": name, "role": "Compute" if index == 0 else "Storage",
            "online": True, "collectedAt": now, "hostname": name, "uptime": 1036800,
            "load": [0.84, 0.65, 0.55] if index == 0 else [0.2, 0.18, 0.12],
            "cores": 8 if index == 0 else 4,
            "memory": {"total": 32 * 1024**3, "used": (12 if index == 0 else 5) * 1024**3},
            "interfaces": [{"name": "eth0" if index == 0 else "eth1", "operstate": "up", "speed": 10000, "mtu": 9000}],
            "services": services,
            "schedules": [
                {"name": "daily-backup.timer", "target": "daily-backup.service", "kind": "timer", "scope": "system", "next": now + 7200, "last": now - 79200, "plumbing": False},
                {"name": "storage-check.timer", "target": "storage-check.service", "kind": "timer", "scope": "system", "next": now + 18000, "last": now - 68400, "plumbing": False},
            ],
            "disks": [
                {"device": "/dev/example" + str(i), "mount": m, "type": "ext4", "total": total * 1024**4,
                 "used": total * 1024**4 * pct / 100, "available": total * 1024**4 * (100 - pct) / 100, "percent": pct}
                for i, (m, total, pct) in enumerate([("/", 0.5, 38), ("/data", 2, 62)] if index == 0 else [("/archive", 8, 87), ("/backups", 4, 42)])
            ],
            "backups": [
                {"name": "Daily encrypted backup", "scope": "artifact", "state": "completed", "last": now - 3600,
                 "plumbing": False, "storage": {"bytes": 24 * 1024**3, "label": "Local", "measuredAt": now - 180},
                 "result": "success", "detail": "Artifact recency only · restore integrity not verified"},
                {"name": "Off-site replication", "scope": "system", "state": "failed" if index == 0 else "completed", "last": now - 7200,
                 "plumbing": False, "storage": {"bytes": 24 * 1024**3, "label": "Replica", "measuredAt": now - 180},
                 "result": "exit-code" if index == 0 else "success", "detail": "Unit result only · restore integrity not verified"},
            ],
            "warnings": [],
        })
    demo_topology = {
        "ingress": [
            {"id": "ingress:demo-proxy", "host": "atlas", "kind": "Reverse Proxy", "label": "LAN & Tailnet Proxy",
             "subtitle": "atlas HTTPS & LAN ports", "badges": [":3000", ":8096", ":8000"],
             "targets": ["stack:atlas:homepage", "stack:atlas:media", "stack:atlas:docs"]}
        ],
        "links": [
            {"id": "link:demo-10g", "host": "atlas", "label": "10GbE Direct Link", "subtitle": "atlas:eth0 ↔ vault:eth1",
             "endpoints": [{"host": "atlas", "interface": "eth0"}, {"host": "vault", "interface": "eth1"}],
             "expectedSpeed": 10000, "expectedMtu": 9000}
        ],
        "storage_aliases": [
            {"host": "atlas", "mount": "/mnt/nas/media", "viaLink": "link:demo-10g",
             "targetDisks": ["disk:vault:/archive"], "label": "NFS Media"}
        ],
    }
    return {"demo": True, "updatedAt": now, "refreshSeconds": 30, "hosts": hosts,
            "topology": build_topology(hosts, demo_topology)}
