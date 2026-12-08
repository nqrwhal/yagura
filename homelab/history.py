"""Bounded local metrics and state transitions; contains private inventory."""
import json
from pathlib import Path
import sqlite3
import threading
import time

from .collector import is_plumbing

ROUTINE = ("running", "completed", "stopped")


class History:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        self.db.executescript("""
          PRAGMA journal_mode=WAL;
          CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY, time REAL, host TEXT, category TEXT,
            name TEXT, scope TEXT, state TEXT, detail TEXT, baseline INTEGER);
          CREATE INDEX IF NOT EXISTS event_entity ON events(host, category, name, scope, time);
          CREATE TABLE IF NOT EXISTS samples (time REAL, host TEXT, data TEXT);
          CREATE INDEX IF NOT EXISTS sample_host ON samples(host, time);
          CREATE TABLE IF NOT EXISTS issues (key TEXT PRIMARY KEY, since REAL, notified REAL, line TEXT);
          CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT);
        """)
        if "baseline" not in [row[1] for row in self.db.execute("PRAGMA table_info(events)")]:
            self.db.execute("ALTER TABLE events ADD COLUMN baseline INTEGER")
        self.last, self.settled = {}, set()
        # A note's state has a space ("restart by dashboard"); an entity's state never does.
        for row in self.db.execute("SELECT host,category,name,scope,state,detail FROM events WHERE state NOT LIKE '% %' ORDER BY id"):
            self.last[tuple(row[:4])] = tuple(row[4:])

    def record(self, snapshot):
        now = time.time()
        with self.lock, self.db:
            for host in snapshot["hosts"]:
                # What this process first finds on a host with no earlier state is a baseline, not a change.
                first = host["id"] not in self.settled
                key = (host["id"], "hosts", host["id"], "")
                self.event(now, key, "online" if host["online"] else "offline", host.get("error", ""), first)
                if not host["online"]:
                    continue
                self.settled.add(host["id"])
                self.db.execute("INSERT INTO samples VALUES (?,?,?)", (now, host["id"], json.dumps({
                    "load": host.get("load"), "memory": host.get("memory"), "uptime": host.get("uptime")})))
                for category in ("services", "backups"):
                    for item in host.get(category, []):
                        # RunningFor / 'Up X minutes' changes are not state changes.
                        key = (host["id"], category, item["name"], item.get("scope", ""))
                        self.event(now, key, item.get("state", "unknown"), item.get("result", ""), first)
            self.db.execute("DELETE FROM events WHERE time < ?", (now - 7 * 86400,))
            self.db.execute("DELETE FROM samples WHERE time < ?", (now - 86400,))

    def event(self, now, key, state, detail, first=False):
        if self.last.get(key) == (state, detail):
            return
        self.db.execute("INSERT INTO events(time,host,category,name,scope,state,detail,baseline) VALUES (?,?,?,?,?,?,?,?)",
                        (now, *key, state, detail, first and key not in self.last))
        self.last[key] = (state, detail)

    def note(self, host, category, name, scope, state, detail):
        """Record something that happened to an entity without treating it as its state."""
        with self.lock, self.db:
            self.db.execute("INSERT INTO events(time,host,category,name,scope,state,detail) VALUES (?,?,?,?,?,?,?)",
                            (time.time(), host, category, name, scope, state, detail))

    def load_issues(self):
        with self.lock:
            return {key: {"since": since, "notified": notified, "line": line} for key, since, notified, line in
                    self.db.execute("SELECT key,since,notified,line FROM issues")}

    def save_issues(self, issues):
        with self.lock, self.db:
            self.db.execute("DELETE FROM issues")
            self.db.executemany("INSERT INTO issues VALUES (?,?,?,?)",
                                [(key, state["since"], state["notified"], state["line"]) for key, state in issues.items()])

    def load_setting(self, name):
        with self.lock:
            row = self.db.execute("SELECT value FROM settings WHERE name=?", (name,)).fetchone()
        return row[0] if row else None

    def save_setting(self, name, value):
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (name, value))

    def query(self, host, category, name, scope):
        with self.lock:
            events = [{"time": t, "state": state, "result": detail} for t, state, detail in self.db.execute(
                "SELECT time,state,detail FROM events WHERE host=? AND category=? AND name=? AND scope=? ORDER BY id DESC LIMIT 100",
                (host, category, name, scope))]
            samples = [{"time": t, **json.loads(data)} for t, data in self.db.execute(
                "SELECT time,data FROM samples WHERE host=? ORDER BY time DESC LIMIT 120", (host,))]
        return {"events": events, "samples": list(reversed(samples))}

    def changes(self, since, timed=()):
        """Events since a time, newest first, without routine noise. `timed` holds the (host, scope, unit) a timer starts."""
        # Left out: baselines; a backup unit's rows, which repeat its service's; and a timer-driven or plumbing
        # unit entering running, completed or stopped with a clean result, unless it is leaving a failure.
        with self.lock:
            rows = self.db.execute("""
              SELECT time,host,category,name,scope,state,detail,
                (SELECT state FROM events p WHERE p.host=e.host AND p.category=e.category AND p.name=e.name
                   AND p.scope=e.scope AND p.id<e.id AND p.state NOT LIKE '% %' ORDER BY p.id DESC LIMIT 1)
              FROM events e WHERE time>=? AND baseline IS NOT 1 AND NOT (category='backups' AND scope<>'artifact')
              ORDER BY id DESC""", (since,)).fetchall()
        return [dict(zip(("time", "host", "category", "name", "scope", "state", "detail"), row)) for row in rows
                if not (row[5] in ROUTINE and row[6] == "success" and row[7] != "failed"
                        and ((row[1], row[4], row[3]) in timed or is_plumbing(row[3], "systemd", row[4])))][:200]
