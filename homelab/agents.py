"""The owner's agents: who they are and what the server lets them do.

An agent holds a token; the private config holds only its SHA-256. An agent acts
only through `Actions.run`, and only within the limits below. They are enforced
here, on every request and again on approval: no agent is trusted to keep them.
"""
import hashlib
import hmac
import logging
import math
import re
import secrets
import threading
import time
import unicodedata

from .actions import ActionError

LOG = logging.getLogger("yagura")
COOLDOWN = 600    # seconds between agent-initiated runs on one entity
HOURLY_CAP = 6    # agent-initiated runs in any rolling hour, all agents together
MAX_PENDING = 5   # requests waiting for approval at once
EXPIRY = 1800     # seconds a request waits for approval


def one_line(text):
    """Untrusted text as one line: each run of whitespace, control and format characters becomes a space."""
    return " ".join("".join(" " if unicodedata.category(char)[0] in "CZ" else char for char in text).split())


class Agents:
    def __init__(self, store):
        self.store = store
        self.tokens = {}
        for index, entry in enumerate(store.config.get("agents", [])):
            # The message names the position only: an entry holds a credential hash.
            if (not isinstance(entry, dict) or set(entry) != {"name", "scope", "token_sha256"}
                    or not isinstance(entry["name"], str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", entry["name"])
                    or entry["scope"] not in ("read", "act")
                    or not isinstance(entry["token_sha256"], str) or not re.fullmatch("[0-9a-f]{64}", entry["token_sha256"])
                    or entry["token_sha256"] in self.tokens or entry["name"] in [name for name, _ in self.tokens.values()]):
                raise ValueError(f"Invalid agents entry {index}")
            self.tokens[entry["token_sha256"]] = (entry["name"], entry["scope"])
        self.lock = threading.RLock()  # guards everything below
        self.pending = {}  # request id -> request, as the snapshot shows it
        self.settled = {}  # request id -> {"status", "detail"} of the latest requests that left `pending`
        self.runs = []     # (time, entity) of each agent-initiated run in the last hour
        self.paused = bool(store.history and store.history.load_setting("agents_paused"))

    def authenticate(self, header):
        """(name, scope) for an `Authorization: Bearer <token>` header that carries an agent's token, else None."""
        scheme, _, token = header.partition(" ")
        presented = hashlib.sha256(token.strip().encode()).hexdigest()
        found = None
        for digest, agent in self.tokens.items():  # every entry is compared, match or not
            if hmac.compare_digest(digest, presented):
                found = agent
        return found if scheme.lower() == "bearer" and token.strip() else None

    def snapshot(self):
        """The snapshot's `agents` block."""
        with self.lock:
            self.expire()
            return {"paused": self.paused, "pending": list(self.pending.values())}

    def pause(self, body):
        """POST /api/agents: the kill switch. It is stored, so a restart does not release it."""
        if not isinstance(body, dict) or set(body) != {"paused"} or not isinstance(body["paused"], bool):
            raise ActionError(400, "Invalid request")
        with self.lock:
            self.paused = body["paused"]
            if self.store.history:
                self.store.history.save_setting("agents_paused", "1" if self.paused else "")
        LOG.warning("Agent actions %s", "paused" if body["paused"] else "resumed")
        return {"paused": body["paused"]}

    def note(self, request, outcome):
        if self.store.history:
            selection = request["selection"]
            self.store.history.note(selection["host"], "services", selection["name"], selection["scope"],
                                    f"{request['verb']} request by {request['agent']}", f"{outcome}. Reason: {request['reason']}")

    def page(self, message):
        """One phone message. `Issues.send` reports failure instead of raising, so paging never blocks an action."""
        if self.store.issues.notify.get("command"):
            self.store.issues.send(message)

    def settle(self, request_id, status, detail):
        with self.lock:
            self.pending.pop(request_id, None)
            self.settled[request_id] = {"status": status, "detail": detail}
            while len(self.settled) > 50:
                del self.settled[next(iter(self.settled))]

    def expire(self):
        with self.lock:
            for request in [request for request in self.pending.values() if request["expiresAt"] <= time.time()]:
                self.settle(request["id"], "expired", "Not approved in time")
                self.note(request, "expired")

    def cooling(self, entity):
        """Seconds until an agent may act on the entity again."""
        with self.lock:
            return max(0, math.ceil(max((when + COOLDOWN - time.time() for when, ran in self.runs if ran == entity), default=0)))

    def refusal(self, host, scope, name, verb):
        """Rules 2 to 5: why this run may not start now, or None."""
        with self.lock:
            if self.paused:
                return "Agent actions are paused"
            try:
                self.store.actions.check(host, name, scope, verb)
            except ActionError as error:
                return error.message
            self.runs = [run for run in self.runs if time.time() - run[0] < 3600]
            wait = self.cooling((host, scope, name))
            if wait:
                return f"An agent acted on {name} in the last {COOLDOWN // 60} minutes; retry in {wait}s"
            if len(self.runs) >= HOURLY_CAP:
                return f"Agents have already run {HOURLY_CAP} actions in the last hour"
        return None

    def refused(self, agent, action_id, detail):
        LOG.warning("Refused %r for agent %s: %s", action_id[:120], agent, detail)
        return {"status": "refused", "detail": detail}

    def request(self, agent, action_id, reason):
        """request_action: rules 1 to 6 in order. An `auto` action runs now; an `approve` action waits for the owner."""
        reason = one_line(reason)
        target = self.store.actions.ids.get(action_id)
        if not reason or not target:
            return self.refused(agent, action_id, "Not an action agents may request" if reason else "A reason is required")
        host, scope, name, verb, tier = target
        with self.lock:
            self.expire()
            refusal = self.refusal(host, scope, name, verb)
            if refusal:
                return self.refused(agent, action_id, refusal)
            if tier == "approve":
                request = next((request for request in self.pending.values() if request["action"] == action_id), None)
                if request:
                    return {"status": "pending", "request": request["id"], "detail": "Already waiting for approval"}
                if len(self.pending) >= MAX_PENDING:
                    return self.refused(agent, action_id, "Too many requests are waiting for approval")
                now = time.time()
                request = {"id": secrets.token_hex(8), "agent": agent, "action": action_id, "verb": verb,
                           "selection": {"host": host, "name": name, "scope": scope}, "reason": reason,
                           "requestedAt": now, "expiresAt": now + EXPIRY}
                self.pending[request["id"]] = request
                self.note(request, "pending")
            else:
                slot = (time.time(), (host, scope, name))
                self.runs.append(slot)  # taken before the lock is released, so no second request can pass the limits meanwhile
        if tier == "approve":
            link = self.store.issues.notify.get("link")
            self.page(f"Agent {agent} asks to {verb} {name} on {host}.\nReason: {reason}" + (f"\n{link}" if link else ""))
            return {"status": "pending", "request": request["id"], "detail": "Waiting for approval on the dashboard"}
        try:
            result = self.store.actions.run(host, name, scope, verb, agent, "Reason: " + reason)
        except ActionError as error:
            with self.lock:
                self.runs.remove(slot)  # nothing ran
            return self.refused(agent, action_id, error.message)
        self.page(f"Agent {agent} ran {verb} on {name} ({host}): {'ok' if result['ok'] else 'failed'}.\nReason: {reason}")
        return {"status": "done" if result["ok"] else "failed", "detail": result["detail"]}

    def approval(self, body):
        """POST /api/approval: the owner approves or denies a pending request. Approving checks rules 2 to 5 again."""
        if (not isinstance(body, dict) or set(body) != {"id", "approve"} or not isinstance(body["id"], str)
                or not isinstance(body["approve"], bool)):
            raise ActionError(400, "Invalid request")
        with self.lock:
            self.expire()
            request = self.pending.get(body["id"])
            if not request:
                return {"ok": False, "detail": "No such pending request"}
            if not body["approve"]:
                self.settle(request["id"], "denied", "Denied on the dashboard")
                self.note(request, "denied")
                return {"ok": True, "detail": "Denied"}
            host, scope, name, verb = self.store.actions.ids[request["action"]][:4]
            refusal = self.refusal(host, scope, name, verb)
            if refusal:
                return {"ok": False, "detail": refusal}
            self.settle(request["id"], "pending", "Approved and running")
            slot = (time.time(), (host, scope, name))
            self.runs.append(slot)
        try:
            result = self.store.actions.run(host, name, scope, verb, request["agent"], "Approved on the dashboard. Reason: " + request["reason"])
        except ActionError as error:
            with self.lock:  # nothing ran: the slot is free and the request waits again
                self.runs.remove(slot)
                self.settled.pop(request["id"], None)
                self.pending[request["id"]] = request
            return {"ok": False, "detail": error.message}
        self.settle(request["id"], "done" if result["ok"] else "failed", result["detail"])
        return result

    def status(self, request_id):
        """get_action_status: where a request stands, or None for an id this process does not hold."""
        with self.lock:
            self.expire()
            if request_id in self.pending:
                return {"status": "pending", "detail": "Waiting for approval on the dashboard"}
            return self.settled.get(request_id)

    def actions(self):
        """list_actions: every action agents may ask for and what would stop it now."""
        rows = []
        for action_id, (host, scope, name, verb, tier) in self.store.actions.ids.items():
            item = self.store.actions.find(host, name, scope)
            rows.append({"id": action_id, "tier": tier, "state": item.get("state", "unknown") if item else "absent",
                         "applies": bool(item) and verb in self.store.actions.available(host, item),
                         "cooldownSeconds": self.cooling((host, scope, name))})
        with self.lock:
            return {"paused": self.paused, "actions": rows}
