"""Fixed-destination Ask proxy. The browser never receives an agent credential."""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener

ALLOWED_CATEGORIES = {"overview", "stacks", "hosts", "services", "disks", "backups", "schedules"}


class AskError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Ask:
    def __init__(self, store):
        self.store = store
        self.secret = secrets.token_bytes(32)
        self.slots = threading.BoundedSemaphore(4)

    @property
    def enabled(self):
        config = self.store.config.get("ask", {})
        return self.store.demo or bool(config.get("url") and os.environ.get(config.get("token_env", "YAGURA_ASK_TOKEN")))

    def _resolve_selection(self, selection):
        with self.store.lock:
            snapshot = self.store.value
            hosts = snapshot.get("hosts", [])
            topology = snapshot.get("topology") or {}
        cat = selection.get("category")
        if cat == "overview":
            if selection["name"] != "overview":
                return None, None, None
            return None, {"name": "overview", "summary": topology.get("summary", {})}, snapshot.get("updatedAt")
        if cat == "stacks":
            node = next((n for n in topology.get("nodes", []) if n.get("id") == selection["name"]), None)
            if not node:
                return None, None, None
            host = next((h for h in hosts if h["id"] == node.get("host")), None)
            return host, node, (host or {}).get("collectedAt") or snapshot.get("updatedAt")
        host = next((h for h in hosts if h["id"] == selection["host"]), None)
        if not host:
            return None, None, None
        if cat == "hosts":
            return (host, host, host.get("collectedAt")) if host["id"] == selection["name"] else (None, None, None)
        item = next(
            (s for s in host.get(cat, [])
             if s.get("name", s.get("mount")) == selection["name"] and s.get("scope", "") == selection["scope"]),
            None,
        )
        return host, item, host.get("collectedAt")

    def reply(self, body, viewer):
        if not self.enabled:
            raise AskError(503, "Ask is not configured")
        if not isinstance(body, dict) or set(body) != {"selection", "message", "conversation"}:
            raise AskError(400, "Invalid question")
        selection, message, conversation = (body.get(k) for k in ("selection", "message", "conversation"))
        if (not isinstance(selection, dict) or set(selection) != {"host", "category", "name", "scope"}
                or selection.get("category") not in ALLOWED_CATEGORIES
                or any(not isinstance(v, str) or len(v) > 200 for v in selection.values())
                or not isinstance(message, str) or not message.strip() or len(message) > 2000
                or not isinstance(conversation, str) or not re.fullmatch(r"[a-f0-9-]{36}", conversation)):
            raise AskError(400, "Invalid question or selection")
        host, item, collected_at = self._resolve_selection(selection)
        if item is None:
            raise AskError(404, "Selection is not in the current inventory")
        if self.store.demo:
            cat = selection["category"]
            if cat == "overview":
                desc = f"Demo fleet: {len(self.store.value.get('hosts', []))} hosts tracked"
                state_str = "demo"
            elif cat == "stacks":
                desc = item.get("description") or item.get("label") or "Synthetic stack"
                state_str = item.get("state", "unknown")
            else:
                desc = item.get("annotation", {}).get("purpose") or item.get("description") or item.get("mount") or item.get("name", "")
                state_str = item.get("state", "online" if host and host.get("online") else "unknown")
            online = True if cat == "overview" else bool(host.get("online")) if host else True
            return {"demo": True,
                    "answer": f"Demo fixture: {str(desc).rstrip('.')}. Observed state: {state_str}.",
                    "unknowns": ["Live model responses are disabled in the synthetic demo."], "nextChecks": [],
                    "online": online, "stale": not online, "collectedAt": collected_at,
                    "sources": [{"id": "demo", "label": "Summary", "view": "summary", "selection": selection, "observedAt": collected_at}]}
        config = self.store.config["ask"]
        endpoint = config["url"]
        parsed = urlsplit(endpoint)
        if (parsed.path != "/api/v1/homelab/ask" or parsed.query or parsed.fragment or parsed.username or parsed.password
                or not parsed.hostname or not (parsed.scheme == "https" or
                    parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost", "::1"))):
            raise AskError(503, "Ask endpoint is not configured correctly")
        session = hmac.new(self.secret, json.dumps([viewer, conversation, selection], sort_keys=True).encode(), hashlib.sha256).hexdigest()
        if not self.slots.acquire(blocking=False):
            raise AskError(429, "Ask is busy. Retry shortly.")
        try:
            request = Request(endpoint, data=json.dumps({"selection": selection, "message": message, "sessionId": session}).encode(),
                              headers={"Content-Type": "application/json", "Authorization": "Bearer " + os.environ[config.get("token_env", "YAGURA_ASK_TOKEN")]})
            with build_opener(NoRedirect).open(request, timeout=125) as response:
                payload = response.read(512_001)
            if len(payload) > 512_000:
                raise ValueError("Oversized answer")
            return json.loads(payload)
        except HTTPError as error:
            messages = {400: "Invalid question", 404: "Selection is no longer available", 413: "Conversation is too large. Reopen Ask.",
                        429: "Ask is busy. Retry shortly.", 503: "Ask is not configured"}
            raise AskError(error.code if error.code in messages else 502, messages.get(error.code, "Ask could not produce a grounded answer. Retry shortly.")) from None
        except (OSError, URLError, ValueError):
            raise AskError(502, "Ask unavailable. Retry shortly.") from None
        finally:
            self.slots.release()
