"""Synthetic fixtures only. Never generate a demo by redacting a real host."""
import time


def snapshot():
    now = time.time()
    hosts = []
    for index, name in enumerate(["atlas", "vault"]):
        services = [
            {"name": n, "description": d, "kind": k, "scope": "container" if k == "docker" else "system",
             "state": s, "detail": "Up 12 days (healthy)" if s == "running" else "Inactive (intentionally stopped)" if s == "stopped" else "Exit code 1",
             "enabled": "enabled", "result": "success" if s != "failed" else "exit-code", "since": "12 days"}
            for n, d, k, s in ([
                ("homepage", "Your homelab start page", "docker", "running"),
                ("media-server", "Personal media library", "docker", "running"),
                ("paperless", "Document archive", "docker", "running"),
                ("postgres", "Application database", "docker", "running"),
                ("minecraft", "Weekend game server", "docker", "stopped"),
                ("daily-backup.service", "Daily encrypted backup", "systemd", "stopped"),
                ("offsite-sync.service", "Off-site replication", "systemd", "failed"),
                ("tailscaled.service", "Private network", "systemd", "running"),
            ] if index == 0 else [
                ("file-share", "Network file sharing", "docker", "running"),
                ("snapshot.service", "Filesystem snapshots", "systemd", "stopped"),
                ("smartd.service", "Disk health monitor", "systemd", "running"),
            ])]
        hosts.append({"id": name, "name": name, "role": "Compute" if index == 0 else "Storage",
                      "online": True, "collectedAt": now, "hostname": name, "uptime": 1036800,
                      "load": [0.84, 0.65, 0.55] if index == 0 else [0.2, 0.18, 0.12], "cores": 8 if index == 0 else 4,
                      "memory": {"total": 32 * 1024**3, "used": (12 if index == 0 else 5) * 1024**3},
                      "services": services,
                      "schedules": [{"name": "daily-backup.timer", "target": "daily-backup.service", "kind": "timer", "scope": "system", "next": now + 7200, "last": now - 79200},
                                    {"name": "storage-check.timer", "target": "storage-check.service", "kind": "timer", "scope": "system", "next": now + 18000, "last": now - 68400}],
                      "disks": [{"device": "/dev/example" + str(i), "mount": m, "type": "ext4", "total": total * 1024**4,
                                 "used": total * 1024**4 * pct / 100, "available": total * 1024**4 * (100-pct) / 100, "percent": pct}
                                for i, (m, total, pct) in enumerate([("/", 0.5, 38), ("/data", 2, 62)] if index == 0 else [("/archive", 8, 87), ("/backups", 4, 42)])],
                      "backups": [{"name": "Daily encrypted backup", "scope": "artifact", "state": "completed", "last": now - 3600,
                                   "storage": {"bytes": 24 * 1024**3, "label": "Local", "measuredAt": now-180},
                                   "result": "success", "detail": "Artifact recency only · restore integrity not verified"},
                                  {"name": "Off-site replication", "scope": "system", "state": "failed" if index == 0 else "completed", "last": now - 7200,
                                   "storage": {"bytes": 24 * 1024**3, "label": "Replica", "measuredAt": now-180},
                                   "result": "exit-code" if index == 0 else "success", "detail": "Unit result only · restore integrity not verified"}],
                      "warnings": []})
    return {"demo": True, "updatedAt": now, "refreshSeconds": 30, "hosts": hosts}
