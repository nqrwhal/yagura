"""The one definition of what is wrong: open issues, since-times and paging."""
import logging
import subprocess
import time

LOG = logging.getLogger("yagura")
DISK_WARN = 85
LOOP_RESTARTS, LOOP_WINDOW = 3, 600
REPEAT_SECONDS = 86400


def find_issues(hosts, loops=None):
    """Issues in the current inventory, keyed by a stable identity. Pure."""
    loops = loops or {}
    found = {}

    def add(host, category, name, scope, level, title, detail="", select=None):
        key = "|".join((host["id"], category, scope, name))
        found[key] = {"key": key, "hostName": host.get("name", host["id"]), "level": level,
                      "title": title, "detail": detail,
                      "selection": {"host": host["id"], "category": category, "name": select or name, "scope": scope}}

    for host in hosts:
        if not host.get("online"):
            add(host, "hosts", host["id"], "", "failed", "Host is unreachable")
        for service in host.get("services", []):
            name, scope = service["name"], service.get("scope", "")
            restarts = loops.get((host["id"], name, scope))
            if service.get("state") == "failed":
                unhealthy = service.get("kind") == "docker"
                add(host, "services", name, scope, "failed",
                    name + (" is unhealthy" if unhealthy else " failed"), service.get("detail" if unhealthy else "result", ""))
            elif restarts or service.get("detail") == "auto-restart":
                # systemd holds a crashed unit in auto-restart between attempts, so a slow loop shows here.
                add(host, "services", name, scope, "failed", name + " keeps restarting",
                    f"{restarts} restarts in {LOOP_WINDOW // 60} min" if restarts else "waiting to restart after a failure")
        for disk in host.get("disks", []):
            if disk.get("percent", 0) >= DISK_WARN:
                add(host, "disks", disk["mount"], "", "warning", f"{disk['mount']} is {disk['percent']}% full",
                    f"{disk.get('available', 0) / 2**30:.0f} GiB free")
        for backup in host.get("backups", []):
            name, scope, state = backup["name"], backup.get("scope", ""), backup.get("state")
            if state == "failed" and "|".join((host["id"], "services", scope, name)) not in found:
                add(host, "backups", name, scope, "failed", name + " failed", backup.get("result") or "")
            elif state == "stale":
                age = (time.time() - backup["last"]) / 3600 if isinstance(backup.get("last"), (int, float)) else None
                add(host, "backups", name, scope, "warning", name + " is stale",
                    f"last success {age:.0f}h ago" if age is not None else "")
            elif state == "unknown" and scope == "artifact":
                # A unit that has not run since boot is also "unknown"; only a missing marker is a problem.
                add(host, "backups", name, scope, "warning", name + " marker is missing or unreadable")
        for warning in host.get("warnings", []):
            add(host, "hosts", warning, "", "warning", "Partial telemetry", warning, select=host["id"])
    return found


class Issues:
    """Tracks when each issue opened and pages on new, lingering and recovered ones."""

    def __init__(self, history=None, notify=None):
        self.history = history
        self.notify = notify or {}
        self.open = history.load_issues() if history else {}
        self.counters = {}

    def loops(self, hosts, now):
        """Entities whose restart counter rose LOOP_RESTARTS times within LOOP_WINDOW."""
        result = {}
        for host in hosts:
            for service in host.get("services", []):
                key = (host["id"], service["name"], service.get("scope", ""))
                seen = [(t, n) for t, n in self.counters.get(key, []) if now - t <= LOOP_WINDOW]
                if service.get("restarts") is not None:  # absent when container metadata was unavailable
                    seen.append((now, service["restarts"]))
                self.counters[key] = seen
                # Count rises only: the counter starts over when a unit or container is recreated.
                rises = sum(max(0, after - before) for (_, before), (_, after) in zip(seen, seen[1:]))
                if rises >= LOOP_RESTARTS:
                    result[key] = rises
        return result

    def update(self, hosts, now=None):
        now = now or time.time()
        current = find_issues(hosts, self.loops(hosts, now))
        before = {key: (state["since"], state["notified"]) for key, state in self.open.items()}
        for key, issue in current.items():
            state = self.open.setdefault(key, {"since": now, "notified": None})
            state["line"] = f"{issue['hostName']}: {issue['title']}"
        gone = [key for key in self.open if key not in current]
        grace = self.notify.get("grace_seconds", 120)
        first = [k for k in current if not self.open[k]["notified"] and now - self.open[k]["since"] >= grace]
        again = [k for k in current if self.open[k]["notified"] and now - self.open[k]["notified"] >= REPEAT_SECONDS]
        recovered = [k for k in gone if self.open[k]["notified"]]
        sections = (("Homelab alert:", first), ("Still open (24h):", again), ("Recovered:", recovered))

        def text(key):
            detail = current[key]["detail"] if key in current else ""
            return "- " + self.open[key]["line"] + (f" ({detail})" if detail else "")

        message = "\n".join(line for heading, keys in sections if keys for line in [heading] + [text(k) for k in keys])
        if message and self.notify.get("link"):
            message += "\n" + self.notify["link"]
        # An undelivered page leaves its issues unmarked, so the next collection retries it.
        if not message or not self.notify.get("command") or self.send(message):
            if self.notify.get("command"):
                for key in first + again:
                    self.open[key]["notified"] = now
            for key in gone:
                del self.open[key]
        if self.history and before != {key: (state["since"], state["notified"]) for key, state in self.open.items()}:
            self.history.save_issues(self.open)
        return sorted(({**issue, "since": self.open[key]["since"]} for key, issue in current.items()),
                      key=lambda issue: issue["since"])

    def send(self, message):
        try:
            subprocess.run([*self.notify["command"], message], check=True, timeout=30, capture_output=True)
            return True
        except (OSError, subprocess.SubprocessError):
            LOG.warning("Issue notification could not be delivered")
            return False
