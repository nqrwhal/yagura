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

    def reply(self, body, viewer):
        if not self.enabled:
            raise AskError(503, "Ask is not configured")
        if not isinstance(body, dict) or set(body) != {"selection", "message", "conversation"}:
            raise AskError(400, "Invalid question")
        selection, message, conversation = (body.get(k) for k in ("selection", "message", "conversation"))
        if (not isinstance(selection, dict) or set(selection) != {"host", "category", "name", "scope"}
                or selection.get("category") != "services"
                or any(not isinstance(v, str) or len(v) > 200 for v in selection.values())
                or not isinstance(message, str) or not message.strip() or len(message) > 2000
                or not isinstance(conversation, str) or not re.fullmatch(r"[a-f0-9-]{36}", conversation)):
            raise AskError(400, "Invalid question or service")
        with self.store.lock:
            host = next((h for h in self.store.value["hosts"] if h["id"] == selection["host"]), None)
            item = next((s for s in host["services"] if s["name"] == selection["name"] and s.get("scope", "") == selection["scope"]), None) if host else None
        if item is None:
            raise AskError(404, "Service is not in the current inventory")
        if self.store.demo:
            description = item.get("annotation", {}).get("purpose") or ("Recorded description: " + item["description"] if item.get("description") else "Purpose is not recorded")
            return {"demo": True, "answer": "Demo fixture: " + description.rstrip(".") + "."
                    + " Observed state: " + item.get("state", "unknown") + ". A state or exit code alone does not establish the application-level cause.",
                    "unknowns": ["Live model responses are disabled in the synthetic demo."], "nextChecks": [],
                    "online": host["online"], "stale": not host["online"], "collectedAt": host.get("collectedAt"),
                    "sources": [{"id": "demo", "label": "Summary", "view": "summary", "selection": selection, "observedAt": host.get("collectedAt")}]}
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
            messages = {400: "Invalid question", 404: "Service is no longer available", 413: "Conversation is too large. Reopen the service.",
                        429: "Ask is busy. Retry shortly.", 503: "Ask is not configured"}
            raise AskError(error.code if error.code in messages else 502, messages.get(error.code, "Ask could not produce a grounded answer. Retry shortly.")) from None
        except (OSError, URLError, ValueError):
            raise AskError(502, "Ask unavailable. Retry shortly.") from None
        finally:
            self.slots.release()
