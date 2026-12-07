"""Small, read-only HTTP server with concurrent background SSH collection."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from http.cookies import SimpleCookie, CookieError
import secrets
import re
from pathlib import Path
import shlex
import socket
import socketserver
import stat
import subprocess
import threading
import time
from urllib.parse import urlsplit, parse_qs

from .collector import collect, diagnostics, usage
from .demo import snapshot as demo_snapshot
from .history import History
from .issues import Issues
from .actions import Actions, ActionError
from .agents import Agents
from . import mcp
from .evidence import inspect_evidence
from .topology import build_topology

ROOT = Path(__file__).resolve().parent.parent
LOG = logging.getLogger("yagura")


def collect_host(host, operation="snapshot", request=None):
    meta = {"id": host["id"], "name": host.get("name", host["id"]), "role": host.get("role", "Linux host")}
    try:
        options = dict(host.get("collector", {}))
        if request:
            options.update(request)
        if host.get("local"):
            data = inspect_evidence(options) if operation == "evidence" else diagnostics(options) if operation == "detail" else usage(options) if operation == "usage" else collect(options)
        else:
            target = host["ssh"]
            if target.startswith("-") or not target or any(c.isspace() for c in target):
                raise ValueError("Invalid SSH target")
            options["operation"] = operation
            encoded = base64.b64encode(json.dumps(options).encode()).decode()
            remote = "python3 - " + shlex.quote(encoded)
            result = subprocess.run(["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
                                     "-o", "StrictHostKeyChecking=yes", target, remote],
                                    input=(ROOT / ("homelab/evidence.py" if operation == "evidence" else "homelab/collector.py")).read_text(),
                                    capture_output=True, text=True, timeout=20 if operation == "evidence" else 90)
            if result.returncode:
                raise RuntimeError("SSH collection failed")
            data = json.loads(result.stdout)
        return {**data, **meta, "online": True} if operation == "snapshot" else data
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired):
        # Do not expose SSH stderr (it may contain private connection details).
        if operation != "snapshot":
            return {"error": "Collection unavailable"}
        return {**meta, "online": False, "collectedAt": None, "error": "Collection unavailable. Check host reachability, SSH access, and Python 3.",
                "interfaces": [], "services": [], "schedules": [], "disks": [], "backups": [], "warnings": []}


class Store:
    def __init__(self, config, demo=False, history=None):
        self.config = config
        self.demo = demo
        self.lock = threading.Lock()
        self.history = history
        self.usage = {}
        self.usage_at = 0
        self.detail_slots = threading.BoundedSemaphore(4)
        self.issues = Issues(history, config.get("notify"))
        self.actions = Actions(self)
        self.agents = Agents(self)
        self.wake = threading.Event()
        initial_hosts = [{"id": h["id"], "name": h.get("name", h["id"]), "role": h.get("role", "Linux host"),
                          "online": False, "error": "First collection in progress",
                          "interfaces": [], "services": [], "schedules": [], "disks": [], "backups": [], "warnings": []}
                         for h in config.get("hosts", [])]
        self.value = {"demo": demo, "updatedAt": None, "refreshSeconds": config.get("refresh_seconds", 30),
                      "hosts": initial_hosts, "issues": [],
                      "topology": build_topology(initial_hosts, config.get("topology", {}))}

    def update(self):
        if self.demo:
            value = demo_snapshot()
        else:
            with ThreadPoolExecutor(max_workers=min(8, max(1, len(self.config["hosts"])))) as pool:
                hosts = list(pool.map(collect_host, self.config["hosts"]))
            with self.lock:
                previous = {host["id"]: host for host in self.value["hosts"]}
            for host in hosts:
                settings = next((h for h in self.config["hosts"] if h["id"] == host["id"]), {})
                annotations = settings.get("annotations", {})
                for category in ("services", "backups", "schedules", "disks"):
                    for item in host.get(category, []):
                        name = item.get("name", item.get("mount"))
                        item["annotation"] = annotations.get(category, {}).get(name, annotations.get(name, {}))
                        if category == "services" and self.actions.available(host["id"], item):
                            item["actions"] = self.actions.available(host["id"], item)
                        if category == "backups":
                            item["storage"] = self.usage.get(host["id"], {}).get(item["name"])
                old = previous.get(host["id"], {})
                if not host["online"] and old.get("collectedAt"):
                    error = host["error"]
                    host.update(old)
                    host.update(online=False, error=error)
            value = {"demo": False, "updatedAt": time.time(),
                     "refreshSeconds": self.config.get("refresh_seconds", 30),
                     "hosts": hosts,
                     "topology": build_topology(hosts, self.config.get("topology", {}))}
        value["issues"] = self.issues.update(value["hosts"])
        with self.lock:
            self.value = value
        if self.history and not self.demo:
            self.history.record(value)

    def update_usage(self):
        if self.demo or time.time() - self.usage_at < 900:
            return
        self.usage_at = time.time()
        for host in self.config["hosts"]:
            if host.get("collector", {}).get("backups"):
                data = collect_host(host, "usage")
                if "error" not in data:
                    self.usage[host["id"]] = data

    def detail(self, query):
        host_id, category, name, scope = (query.get(k, [""])[0] for k in ("host", "category", "name", "scope"))
        if category not in ("hosts", "services", "schedules", "backups", "disks", "stacks"):
            return None
        with self.lock:
            snap = dict(self.value)
            host = next((h for h in snap["hosts"] if h["id"] == host_id), None)
        if category == "stacks":
            topology = snap.get("topology") or {}
            node = next((n for n in topology.get("nodes", []) if n.get("id") == name), None)
            if not node:
                return None
            node_host = next((h for h in snap["hosts"] if h["id"] == node.get("host")), host)
            edges = [e for e in topology.get("edges", []) if e.get("from") == name or e.get("to") == name]
            by_id = {n["id"]: n for n in topology.get("nodes", [])}
            neighbors = [
                {"direction": "in" if e["to"] == name else "out", "edge": e,
                 "node": {k: by_id[nid].get(k) for k in ("id", "lane", "nodeType", "label", "state", "host", "selection") if k in by_id.get(nid, {})}}
                for e in edges
                for nid in [e["from"] if e["to"] == name else e["to"]]
                if nid in by_id
            ]
            return {"item": node, "host": node_host["name"] if node_host else node.get("hostName", ""),
                    "online": node_host["online"] if node_host else True,
                    "collectedAt": node_host.get("collectedAt") if node_host else snap.get("updatedAt"),
                    "history": {"events": [], "samples": node_host and self.history.query(node_host["id"], "hosts", node_host["id"], "")["samples"] if self.history and node_host else []},
                    "diagnostics": {"fields": {}, "neighbors": neighbors}}
        if not host:
            return None
        item = host if category == "hosts" else next((s for s in host[category] if s.get("name", s.get("mount")) == name and s.get("scope", "") == scope), None)
        if item is None:
            return None
        result = {"item": item, "host": host["name"], "online": host["online"], "collectedAt": host.get("collectedAt"), "history": {"events": [], "samples": []}, "diagnostics": {}}
        if self.history:
            result["history"] = self.history.query(host_id, category, name, scope)
        if self.demo:
            now = time.time()
            if category in ("hosts", "services", "backups"):
                result["history"]["events"] = [{"time": now-7200, "state": item.get("state", "online"), "result": item.get("result", "success")}, {"time": now-86400, "state": "running" if category != "hosts" else "online", "result": "success"}]
            result["history"]["samples"] = [{"time": now - (23-i)*300, "load": [host["load"][0] * (0.65 + (i * 7 % 13) / 20)], "memory": host["memory"]} for i in range(24)]
            if category in ("services", "backups", "schedules") and item.get("scope") != "artifact" and item.get("kind") != "cron":
                result["diagnostics"] = {"fields": {"Result": item.get("result", "success"), "ExecMainStatus": "1" if item.get("state") == "failed" else "0", "NRestarts": "0", "MemoryCurrent": "67108864", "TasksCurrent": "4"}, "collectedAt": now}
        elif category in ("services", "backups", "schedules") and host["online"] and item.get("kind", "systemd") not in ("cron", "artifact") and item.get("scope") != "artifact":
            configured = next(h for h in self.config["hosts"] if h["id"] == host_id)
            if self.detail_slots.acquire(blocking=False):
                try:
                    result["diagnostics"] = collect_host(configured, "detail", {"name": name, "scope": scope, "kind": item.get("kind", "systemd")})
                finally:
                    self.detail_slots.release()
            else:
                result["diagnostics"] = {"error": "Busy. Retry shortly."}
        return result

    def evidence(self, query):
        keys = {"host", "category", "name", "scope", "action", "path", "start", "query"}
        if set(query) - keys or any(len(v) != 1 or len(v[0]) > 240 for v in query.values()):
            return None
        params = {k: v[0] for k, v in query.items()}
        if params.get("category") != "services" or params.get("action", "context") not in ("context", "tree", "read", "search", "logs"):
            return None
        if "start" in params:
            # A query string carries text; the reader takes a line number.
            if not re.fullmatch("[0-9]{1,6}", params["start"]):
                return None
            params["start"] = int(params["start"])
        with self.lock:
            host = next((h for h in self.value["hosts"] if h["id"] == params.get("host")), None)
            item = next((s for s in host["services"] if s["name"] == params.get("name") and s.get("scope", "") == params.get("scope", "")), None) if host else None
        if item is None:
            return None
        if self.demo or not host["online"]:
            return {"available": False, "entries": [], "files": [], "warnings": ["Live source evidence is unavailable"]}
        configured = next(h for h in self.config["hosts"] if h["id"] == host["id"])
        options = {**params, "kind": item.get("kind", "systemd"),
                   "mapping": configured.get("source_mappings", {}).get(item.get("scope", "") + ":" + item["name"]),
                   "source_roots": configured.get("source_roots", [])}
        if not self.detail_slots.acquire(blocking=False):
            return {"error": "Busy. Retry shortly."}
        try:
            return collect_host(configured, "evidence", options)
        finally:
            self.detail_slots.release()

    def changes(self, hours=24):
        with self.lock:
            hosts = self.value["hosts"]
        names = {host["id"]: host.get("name", host["id"]) for host in hosts}
        timed = {(host["id"], job.get("scope", ""), job.get("target")) for host in hosts for job in host.get("schedules", [])}
        events = self.history.changes(time.time() - hours * 3600, timed) if self.history else []
        return {"events": [{**event, "hostName": names.get(event["host"], event["host"])} for event in events]}

    def loop(self):
        while True:
            try:
                self.update()
                self.update_usage()
                self.agents.expire()
            except Exception:
                LOG.exception("Snapshot collection failed")
            self.wake.wait(max(10, self.config.get("refresh_seconds", 30)))
            self.wake.clear()

    def read(self):
        with self.lock:
            value = dict(self.value)
        value["branding"] = {**json.loads((ROOT / "branding.json").read_text()), **self.config.get("branding", {})}
        value["agents"] = self.agents.snapshot()
        return json.dumps(value).encode()


def handler_for(store):
    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(ROOT / "web"), **kwargs)

        def end_headers(self):
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.send_header("Cache-Control", "no-store")
            if urlsplit(self.path).path in ("/", "/index.html", "/api/snapshot") and not self.viewer():
                self.send_header("Set-Cookie", "yagura_viewer=" + secrets.token_hex(32) + "; HttpOnly; SameSite=Strict; Path=/")
            super().end_headers()

        def viewer(self):
            cookie = SimpleCookie()
            try:
                cookie.load(self.headers.get("Cookie", ""))
                value = cookie["yagura_viewer"].value
                return value if re.fullmatch(r"[a-f0-9]{64}", value) else None
            except (KeyError, ValueError, CookieError):
                return None

        def reply(self, status, data=None, headers=()):
            payload = b"" if data is None else json.dumps(data).encode()
            self.send_response(status)
            for name, value in headers:
                self.send_header(name, value)
            if data is not None:
                self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def rpc(self):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            if length > 65536:
                return self.reply(413, mcp.failure(None, -32600, "Request is too large"))
            try:
                # Read before any refusal: a client still sending its body would get a broken pipe in place of the answer.
                self.connection.settimeout(5)
                body = self.rfile.read(max(length, 0))
            except OSError:
                body = b""
            # No browser may call this, and a browser sends Origin with every POST.
            if self.headers.get("Origin") is not None:
                return self.reply(403, mcp.failure(None, -32600, "Requests with an Origin are refused"))
            agent = store.agents.authenticate(self.headers.get("Authorization", ""))
            if not agent:
                return self.reply(401, mcp.failure(None, -32600, "A valid bearer token is required"), [("WWW-Authenticate", "Bearer")])
            if self.headers.get("MCP-Protocol-Version", mcp.VERSIONS[0]) not in mcp.VERSIONS:
                return self.reply(400, mcp.failure(None, -32600, "Unsupported protocol version"))
            try:
                message = json.loads(body)
            except (ValueError, RecursionError):
                return self.reply(400, mcp.failure(None, -32700, "Parse error"))
            self.reply(*mcp.handle(store, *agent, message))

        def do_DELETE(self):
            if urlsplit(self.path).path == "/mcp":
                self.reply(405, None, [("Allow", "POST")])
            else:
                self.send_error(501)

        def do_POST(self):
            if urlsplit(self.path).path == "/mcp":
                return self.rpc()
            routes = {"/api/action": lambda body: store.actions.request(body, "dashboard"),
                      "/api/approval": store.agents.approval, "/api/agents": store.agents.pause}
            if self.path not in routes:
                self.send_error(501)
                return
            status, data = 200, None
            try:
                origin = urlsplit(self.headers.get("Origin", ""))
                if (origin.scheme not in ("http", "https") or origin.netloc != self.headers.get("Host")
                        or origin.path not in ("", "/") or origin.query or origin.fragment
                        or self.headers.get("X-Yagura-Action") != "1" or not self.viewer()
                        or self.headers.get("Sec-Fetch-Site") == "cross-site"
                        # The dashboard's own POSTs are never served on the Unix socket; agents there use /mcp.
                        or not isinstance(self.client_address, tuple)):
                    raise ActionError(403, "Reload and retry")
                if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                    raise ActionError(415, "JSON is required")
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 12_000:
                    raise ActionError(413, "Request is too large")
                self.connection.settimeout(5)
                body = json.loads(self.rfile.read(length))
                data = routes[self.path](body)
            except ActionError as error:
                status, data = error.status, {"error": error.message}
            except (ValueError, RecursionError, OSError):
                status, data = 400, {"error": "Invalid request"}
            payload = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def address_string(self):
            return self.client_address[0] if isinstance(self.client_address, tuple) else "local"

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/mcp":
                return self.reply(405, None, [("Allow", "POST")])
            if path in ("/api/detail", "/api/evidence", "/api/changes"):
                query = parse_qs(urlsplit(self.path).query)
                if path == "/api/changes":
                    hours = query.get("hours", ["24"])[0]
                    data = store.changes(int(hours)) if re.fullmatch("[0-9]{1,3}", hours) and 1 <= int(hours) <= 168 else None
                else:
                    data = store.evidence(query) if path == "/api/evidence" else store.detail(query)
                if data is None:
                    self.send_error(404)
                    return
                body = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path in ("/api/snapshot", "/healthz"):
                body = store.read() if path == "/api/snapshot" else b'{"status":"ok"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif path in ("/", "/index.html", "/app.js", "/style.css", "/icon.svg"):
                super().do_GET()
            else:
                self.send_error(404)

        def do_HEAD(self):
            if urlsplit(self.path).path not in ("/", "/index.html", "/app.js", "/style.css", "/icon.svg"):
                self.send_error(404)
                return
            super().do_HEAD()

        def list_directory(self, path):
            self.send_error(404)

    return Handler


def main():
    parser = argparse.ArgumentParser(description="Yagura — read-only homelab dashboard")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--socket", type=Path, help="Optional local Unix socket for agent integration")
    args = parser.parse_args()
    if not args.demo and not args.config:
        parser.error("Use --demo or --config /path/to/private/config.json")
    config = json.loads(args.config.read_text()) if args.config else {"hosts": []}
    if not args.demo and not config.get("hosts"):
        parser.error("The configuration must contain at least one host")
    ids = [h["id"] for h in config.get("hosts", [])]
    if len(ids) != len(set(ids)):
        parser.error("Host ids must be unique")
    history = None if args.demo else History(args.data_dir / "history.sqlite3")
    store = Store(config, args.demo, history)
    if args.demo:
        store.update()
    threading.Thread(target=store.loop, daemon=True).start()
    logging.basicConfig(level=logging.INFO)
    LOG.info("Listening on %s:%s (%s)", args.bind, args.port, "demo" if args.demo else "live")
    if args.socket:
        args.socket.parent.mkdir(parents=True, exist_ok=True)
        if args.socket.exists():
            if not stat.S_ISSOCK(args.socket.stat().st_mode):
                parser.error("Socket path exists and is not a socket")
            probe = socket.socket(socket.AF_UNIX)
            try:
                probe.connect(str(args.socket))
            except ConnectionRefusedError:
                args.socket.unlink()
            else:
                parser.error("Socket is already in use")
            finally:
                probe.close()
        class UnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
            daemon_threads = True
        unix_server = UnixHTTPServer(str(args.socket), handler_for(store))
        args.socket.chmod(0o660)
        threading.Thread(target=unix_server.serve_forever, daemon=True).start()
    ThreadingHTTPServer((args.bind, args.port), handler_for(store)).serve_forever()


if __name__ == "__main__":
    main()
