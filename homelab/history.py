"""Bounded local metrics and state transitions; contains private inventory."""
import json
from pathlib import Path
import sqlite3
import threading
import time


class History:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        self.db.executescript("""
          PRAGMA journal_mode=WAL;
          CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY, time REAL, host TEXT, category TEXT,
            name TEXT, scope TEXT, state TEXT, detail TEXT);
          CREATE INDEX IF NOT EXISTS event_entity ON events(host, category, name, scope, time);
          CREATE TABLE IF NOT EXISTS samples (time REAL, host TEXT, data TEXT);
          CREATE INDEX IF NOT EXISTS sample_host ON samples(host, time);
        """)
        self.last = {}
        for row in self.db.execute("SELECT host,category,name,scope,state,detail FROM events ORDER BY id"):
            self.last[tuple(row[:4])] = tuple(row[4:])

    def record(self, snapshot):
        now = time.time()
        with self.lock, self.db:
            for host in snapshot["hosts"]:
                key = (host["id"], "hosts", host["id"], "")
                self.event(now, key, "online" if host["online"] else "offline", host.get("error", ""))
                if not host["online"]:
                    continue
                self.db.execute("INSERT INTO samples VALUES (?,?,?)", (now, host["id"], json.dumps({
                    "load": host.get("load"), "memory": host.get("memory"), "uptime": host.get("uptime")})))
                for category in ("services", "backups"):
                    for item in host.get(category, []):
                        # RunningFor / 'Up X minutes' changes are not state changes.
                        key = (host["id"], category, item["name"], item.get("scope", ""))
                        self.event(now, key, item.get("state", "unknown"), item.get("result", ""))
            self.db.execute("DELETE FROM events WHERE time < ?", (now - 7 * 86400,))
            self.db.execute("DELETE FROM samples WHERE time < ?", (now - 86400,))

    def event(self, now, key, state, detail):
        if self.last.get(key) == (state, detail):
            return
        self.db.execute("INSERT INTO events(time,host,category,name,scope,state,detail) VALUES (?,?,?,?,?,?,?)",
                        (now, *key, state, detail))
        self.last[key] = (state, detail)

    def query(self, host, category, name, scope):
        with self.lock:
            events = [{"time": t, "state": state, "result": detail} for t, state, detail in self.db.execute(
                "SELECT time,state,detail FROM events WHERE host=? AND category=? AND name=? AND scope=? ORDER BY id DESC LIMIT 100",
                (host, category, name, scope))]
            samples = [{"time": t, **json.loads(data)} for t, data in self.db.execute(
                "SELECT time,data FROM samples WHERE host=? ORDER BY time DESC LIMIT 120", (host,))]
        return {"events": events, "samples": list(reversed(samples))}
