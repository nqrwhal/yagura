"""Allowlisted start, stop and restart for local containers and user units.

No caller supplies a command. The private config names each entity and its
verbs, and the argument vector is built from that entry alone. The dashboard
and agents both run through `Actions.run`.
"""
import subprocess
import threading

VERBS = {"start": ("stopped", "completed", "failed"), "stop": ("running", "failed"), "restart": ("running", "failed")}


class ActionError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


class Actions:
    def __init__(self, store):
        self.store = store
        self.busy = threading.Lock()
        self.allowed, tiers = {}, {}
        local = {host["id"] for host in store.config.get("hosts", []) if host.get("local")}
        for entry in store.config.get("actions", []):
            # System units and remote hosts need privileges or reach this process does not have.
            if (entry.get("host") not in local or entry.get("scope") not in ("container", "user")
                    or not entry.get("verbs") or set(entry["verbs"]) - set(VERBS)
                    or not entry.get("names") or not all(isinstance(name, str) and name for name in entry["names"])
                    or entry.get("agent") not in (None, "auto", "approve")):
                raise ValueError("Invalid actions entry: " + repr(entry.get("names")))
            for name in entry["names"]:
                self.allowed[(entry["host"], entry["scope"], name)] = list(entry["verbs"])
                tiers[(entry["host"], entry["scope"], name)] = entry.get("agent")
        # What agents may ask for, "host/scope/name/verb" -> (host, scope, name, verb, tier). An id is only a key into this.
        self.ids = {"/".join((*entity, verb)): (*entity, verb, tiers[entity])
                    for entity, verbs in self.allowed.items() if tiers[entity] for verb in verbs}

    def available(self, host_id, item):
        """Allowlisted verbs that apply to the item's current state."""
        verbs = self.allowed.get((host_id, item.get("scope", ""), item["name"]), ())
        return [verb for verb in verbs if item.get("state") in VERBS[verb]]

    def find(self, host_id, name, scope):
        """The entity in the current inventory, or None when it is absent or its host is offline."""
        with self.store.lock:
            host = next((h for h in self.store.value["hosts"] if h["id"] == host_id), None)
            item = next((s for s in host["services"] if s["name"] == name and s.get("scope", "") == scope), None) if host else None
        return item if host and host["online"] else None

    def check(self, host_id, name, scope, verb):
        """Raise unless the verb is allowlisted for the entity and applies to its current state."""
        if verb not in self.allowed.get((host_id, scope, name), ()):
            raise ActionError(403, "This action is not on the allowlist")
        item = self.find(host_id, name, scope)
        if item is None:
            raise ActionError(404, "Not in the current inventory")
        if verb not in self.available(host_id, item):
            raise ActionError(409, f"{name} is {item.get('state')}; {verb} does not apply")

    def request(self, body, actor):
        if (not isinstance(body, dict) or set(body) != {"selection", "verb"} or not isinstance(body["selection"], dict)
                or set(body["selection"]) != {"host", "name", "scope"}
                or any(not isinstance(value, str) for value in (*body["selection"].values(), body["verb"]))):
            raise ActionError(400, "Invalid action")
        return self.run(*(body["selection"][key] for key in ("host", "name", "scope")), body["verb"], actor)

    def run(self, host_id, name, scope, verb, actor, note=""):
        """The one place a command is built and run, for the dashboard and for agents."""
        self.check(host_id, name, scope, verb)
        argv = ["docker", verb, "--", name] if scope == "container" else ["systemctl", "--user", verb, "--", name]
        if not self.busy.acquire(blocking=False):
            raise ActionError(429, "Another action is running")
        try:
            result = subprocess.run(argv, capture_output=True, text=True, timeout=120)
            ok, detail = result.returncode == 0, (result.stderr.strip().splitlines() or [""])[-1][:200]
        except (OSError, subprocess.TimeoutExpired):
            ok, detail = False, "did not finish"
        finally:
            self.busy.release()
        if self.store.history:
            self.store.history.note(host_id, "services", name, scope, f"{verb} by {actor}",
                                    ("ok" if ok else "failed: " + detail) + (". " + note if note else ""))
        self.store.wake.set()
        return {"ok": ok, "detail": detail}
