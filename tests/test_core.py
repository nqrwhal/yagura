import json
import os
from pathlib import Path
import re
import subprocess
import threading
import tempfile
import time
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from homelab import collector, evidence
from homelab.actions import ActionError
from homelab.demo import snapshot
from homelab.server import Store, collect_host, handler_for
from homelab.history import History
from homelab.issues import Issues, find_issues
from homelab.topology import build_topology


class CollectorTests(unittest.TestCase):
    def test_transient_unit_description_does_not_expose_command(self):
        self.assertEqual(collector.safe_description("[systemd-run] /bin/job --token=private"), "Transient service")
        self.assertEqual(collector.safe_description("Nightly archive"), "Nightly archive")

    @patch("homelab.collector.run")
    def test_storage_is_unmeasured_if_any_path_fails(self, run):
        run.side_effect = ["40 /sample/one", ""]
        value = collector.usage({"backups": {"sample.service": {"storage_paths": ["/sample/one", "/sample/two"]}}})
        self.assertIsNone(value["sample.service"]["bytes"])

    @patch("homelab.collector.run", return_value="Result=exit-code\nExecMainStatus=1")
    def test_diagnostics_use_allowlisted_properties_and_argument_boundary(self, run):
        value = collector.diagnostics({"name": "sample.service", "scope": "user", "kind": "systemd"})
        args = run.call_args.args[0]
        self.assertEqual(args[-2:], ["--", "sample.service"])
        self.assertNotIn("Environment", args[-3])
        self.assertNotIn("ExecStart", args[-3])
        self.assertEqual(value["fields"]["Result"], "exit-code")

    def test_stopped_and_completed_are_not_failures(self):
        self.assertEqual(collector.service_state("inactive", "dead"), "stopped")
        self.assertEqual(collector.service_state("active", "exited"), "completed")
        self.assertEqual(collector.service_state("failed", "failed"), "failed")

    def test_plumbing_classifier_preserves_failures_and_containers(self):
        self.assertTrue(collector.is_plumbing("org.gnome.SettingsDaemon.Power.service", "systemd", "user", "running"))
        self.assertFalse(collector.is_plumbing("org.gnome.SettingsDaemon.Power.service", "systemd", "user", "failed"))
        self.assertFalse(collector.is_plumbing("gnome-remote-desktop-headless.service", "systemd", "user", "running"))
        self.assertFalse(collector.is_plumbing("sample-container", "docker", "container", "running"))

    @patch("homelab.collector.run")
    def test_systemd_results_and_microsecond_timestamps(self, run):
        run.side_effect = [
            "Id=backup.service\nDescription=Archive\nActiveState=inactive\nSubState=dead\nResult=success\nExecMainExitTimestamp=Tue 2026-01-01 01:00:00 UTC\n\n"
            "Id=bad.service\nDescription=Failed job\nActiveState=failed\nSubState=failed\nResult=exit-code\nNRestarts=4\n",
            "bad.service loaded failed failed Failed job\nmnt-pool.mount loaded failed failed /mnt/pool\n",
            '[{"unit":"backup.timer","activates":"backup.service","next":1760000000000000,"last":18446744073709551615}]',
        ]
        services, timers = collector.systemd("system", [])
        self.assertEqual([(s["name"], s["state"]) for s in services],
                         [("backup.service", "stopped"), ("bad.service", "failed"), ("mnt-pool.mount", "failed")])
        self.assertEqual(services[0]["result"], "success")
        self.assertEqual(services[1]["restarts"], 4)
        self.assertEqual(timers[0]["next"], 1760000000)
        self.assertIsNone(timers[0]["last"])

    @patch("homelab.collector.subprocess.run")
    def test_capability_errors_do_not_leak_stderr(self, run):
        run.return_value = subprocess.CompletedProcess([], 1, "", "sensitive connection details")
        warnings = []
        self.assertEqual(collector.run(["docker", "ps"], warnings, "containers"), "")
        self.assertEqual(warnings, ["containers unavailable (permissions or unsupported command)"])

    @patch("homelab.collector.shutil.which", return_value="/usr/bin/docker")
    @patch("homelab.collector.run")
    def test_unhealthy_container_and_exited_container_are_distinct(self, run, which):
        run.return_value = '\n'.join(json.dumps(row) for row in [
            {"Names": "bad", "State": "running", "Status": "Up 2 hours (unhealthy)"},
            {"Names": "paused", "State": "exited", "Status": "Exited (0) 2 hours ago"},
        ])
        self.assertEqual([s["state"] for s in collector.docker([])], ["failed", "stopped"])

    @patch("homelab.collector.shutil.which", return_value="/usr/bin/docker")
    @patch("homelab.collector.run")
    def test_docker_inspect_enrichment_resolves_network_container_and_filters_secrets(self, run, which):
        ps_lines = '\n'.join(json.dumps(row) for row in [
            {"Names": "vpn", "State": "running", "Status": "Up 1 hour (healthy)", "Image": "example/vpn"},
            {"Names": "app", "State": "running", "Status": "Up 1 hour", "Image": "example/app"},
        ])
        inspect_lines = '\n'.join(json.dumps(row) for row in [
            {
                "Id": "111111111111aaaa",
                "Name": "/vpn",
                "RestartCount": 0,
                "State": {"Health": {"Status": "healthy"}},
                "Config": {"Labels": {"com.docker.compose.project": "media", "com.docker.compose.service": "vpn"}},
                "HostConfig": {"NetworkMode": "media_net"},
                "NetworkSettings": {"Networks": {"media_net": {}}, "Ports": {"8081/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8081"}]}},
                "Mounts": [],
            },
            {
                "Id": "222222222222bbbb",
                "Name": "/app",
                "RestartCount": 1,
                "State": {},
                "Config": {"Labels": {"com.docker.compose.project": "media", "com.docker.compose.service": "app"}},
                "HostConfig": {"NetworkMode": "container:111111111111aaaa"},
                "NetworkSettings": {"Networks": {}, "Ports": {}},
                "Mounts": [
                    {"Type": "bind", "Source": "/srv/media", "Destination": "/data", "RW": True},
                    {"Type": "bind", "Source": "/home/user/.secrets/token", "Destination": "/run/secrets/token", "RW": False},
                ],
            },
        ])
        run.side_effect = [ps_lines, inspect_lines]
        items = collector.docker([])
        by_name = {item["name"]: item for item in items}
        self.assertEqual(by_name["vpn"]["ports"], ["127.0.0.1:8081->8081/tcp"])
        self.assertEqual(by_name["app"]["networkMode"], "container:vpn")
        self.assertEqual(len(by_name["app"]["mounts"]), 1)
        self.assertEqual(by_name["app"]["mounts"][0]["source"], "/srv/media")

    @patch("homelab.collector.glob.glob", return_value=[])
    @patch("homelab.collector.pathlib.Path.read_text", side_effect=OSError)
    @patch("homelab.collector.subprocess.run")
    def test_cron_commands_and_secrets_are_omitted(self, run, read, glob):
        run.return_value = subprocess.CompletedProcess([], 0, "# disabled\nTOKEN=private\n0 3 * * * TOKEN=private /bin/backup --password private\n", "")
        jobs = collector.cron([])
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["schedule"], "0 3 * * *")
        self.assertNotIn("private", json.dumps(jobs))
        self.assertNotIn("password", json.dumps(jobs))

    @patch.multiple("homelab.collector", systemd=lambda scope, warnings: ([], []), docker=lambda warnings: [],
                    cron=lambda warnings: [], disks=lambda warnings: [])
    def test_snapshot_age_comes_from_dated_name_not_inherited_mtime(self):
        # A btrfs snapshot keeps its source directory's timestamps.
        today = time.strftime("%Y-%m-%d")
        with tempfile.TemporaryDirectory() as dated, tempfile.TemporaryDirectory() as undated:
            for base, names in ((dated, ("critical-2020-01-01", "critical-" + today)), (undated, ("weekly",))):
                for name in names:
                    Path(base, name).mkdir()
                    os.utime(Path(base, name), (1_000_000, 1_000_000))
            fresh, old = collector.collect({"backup_artifacts": [
                {"name": "dated", "latest_dir": dated}, {"name": "undated", "latest_dir": undated}]})["backups"]
        self.assertEqual(fresh["state"], "completed")
        self.assertIn("critical-" + today, fresh["detail"])
        self.assertEqual(fresh["last"], time.mktime(time.strptime(today, "%Y-%m-%d")))
        self.assertEqual((old["state"], old["last"]), ("stale", 1_000_000))


class EvidenceAndTopologyTests(unittest.TestCase):
    def test_evidence_redacts_secrets_while_preserving_paths(self):
        sample = (
            "POSTGRES_PASSWORD=supersecret\n"
            "Bearer sk-secretkey1234567890\n"
            "https://example.invalid/feed?token=secret123\n"
            "volumes: /srv/pool/media:/media\n"
        )
        red = evidence.redact(sample)
        self.assertNotIn("supersecret", red)
        self.assertNotIn("sk-secretkey1234567890", red)
        self.assertNotIn("secret123", red)
        self.assertIn("/srv/pool/media:/media", red)

    def test_root_for_resolves_compose_subdirectory_inside_source_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stack_dir = root / "docker" / "sample-stack"
            stack_dir.mkdir(parents=True)
            with patch("homelab.evidence.command", return_value=str(stack_dir) + "\n"):
                resolved, eps = evidence.root_for({
                    "kind": "docker",
                    "name": "sample",
                    "scope": "container",
                    "source_roots": [str(root / "docker")],
                })
                self.assertEqual(resolved, stack_dir.resolve())
                self.assertEqual(eps, [])

    def test_demo_topology_structure(self):
        data = snapshot()
        topo = data["topology"]
        self.assertEqual([l["id"] for l in topo["lanes"]], ["ingress", "compute", "storage", "protection"])
        self.assertTrue(any(n["nodeType"] == "link" for n in topo["nodes"]))
        self.assertTrue(any(n["dormant"] for n in topo["nodes"]))
        self.assertTrue(any(e["kind"] == "storage" for e in topo["edges"]))


class StoreTests(unittest.TestCase):
    def test_history_records_only_transitions_and_survives_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            path = directory + "/history.sqlite3"
            history = History(path)
            data = snapshot()
            history.record(data)
            history.record(data)
            events = history.query("atlas", "services", "offsite-sync.service", "system")["events"]
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["state"], "failed")
            history.db.close()
            reopened = History(path)
            reopened.record(data)
            self.assertEqual(len(reopened.query("atlas", "services", "offsite-sync.service", "system")["events"]), 1)
            reopened.db.close()

    def test_issues_cover_each_kind_once_and_ignore_units_that_have_not_run(self):
        host = {"id": "atlas", "name": "Atlas", "online": False, "warnings": ["containers unavailable"],
                "services": [{"name": "sync.service", "scope": "system", "kind": "systemd", "state": "failed", "result": "exit-code"},
                             {"name": "web", "scope": "container", "kind": "docker", "state": "failed", "detail": "Up 1 hour (unhealthy)"},
                             {"name": "idle.service", "scope": "system", "kind": "systemd", "state": "stopped"}],
                "disks": [{"mount": "/data", "percent": 91, "available": 5 * 2**30}, {"mount": "/", "percent": 40}],
                "backups": [{"name": "sync.service", "scope": "system", "state": "failed", "result": "exit-code"},
                            {"name": "nightly.service", "scope": "system", "state": "unknown"},
                            {"name": "marker", "scope": "artifact", "state": "unknown"},
                            {"name": "mirror", "scope": "artifact", "state": "stale", "last": 1_000_000}]}
        issues = find_issues([host])
        self.assertEqual(sorted(i["title"] for i in issues.values()),
                         ["/data is 91% full", "Host is unreachable", "Partial telemetry", "marker marker is missing or unreadable",
                          "mirror is stale", "sync.service failed", "web is unhealthy"])
        self.assertEqual(issues["atlas|hosts||containers unavailable"]["selection"]["name"], "atlas")

    def test_pages_wait_for_grace_repeat_daily_and_retry_until_delivered(self):
        bad = [{"id": "atlas", "name": "Atlas", "online": True,
                "services": [{"name": "sync.service", "scope": "system", "kind": "systemd", "state": "failed",
                              "result": "exit-code"}]}]
        good = [{"id": "atlas", "name": "Atlas", "online": True, "services": []}]
        with tempfile.TemporaryDirectory() as directory:
            history = History(directory + "/history.sqlite3")
            tracker = Issues(history, {"command": ["notify"], "link": "https://dash.example"})
            with patch.object(Issues, "send", return_value=True) as send:
                self.assertEqual(tracker.update(bad, now=1000)[0]["since"], 1000)
                send.assert_not_called()                    # a blip shorter than the grace period never pages
                tracker.update(bad, now=1200)
                send.assert_called_once_with("Homelab alert:\n- Atlas: sync.service failed (exit-code)\nhttps://dash.example")
                tracker.update(bad, now=1300)
                self.assertEqual(send.call_count, 1)
                reopened = Issues(history, {"command": ["notify"]})   # a restart neither forgets nor re-pages
                self.assertEqual(reopened.update(bad, now=1400)[0]["since"], 1000)
                self.assertEqual(send.call_count, 1)
                reopened.update(bad, now=1200 + 86400)
                send.assert_called_with("Still open (24h):\n- Atlas: sync.service failed (exit-code)")
            with patch.object(Issues, "send", return_value=False) as send:
                self.assertEqual(reopened.update(good, now=90000), [])
            with patch.object(Issues, "send", return_value=True) as send:
                reopened.update(good, now=90030)
                send.assert_called_once_with("Recovered:\n- Atlas: sync.service failed")
                reopened.update(good, now=90060)
                self.assertEqual(send.call_count, 1)
            history.db.close()

    def test_repeated_restarts_are_an_issue_until_they_stop(self):
        def hosts(restarts):
            return [{"id": "atlas", "name": "Atlas", "online": True,
                     "services": [{"name": "web", "scope": "container", "kind": "docker", "state": "running", "restarts": restarts}]}]
        tracker = Issues()
        self.assertEqual(tracker.update(hosts(7), now=1000), [])
        self.assertEqual(tracker.update(hosts(8), now=1030), [])
        self.assertEqual(tracker.update(hosts(10), now=1060)[0]["title"], "web keeps restarting")
        self.assertEqual(tracker.update(hosts(10), now=1700), [])

    def test_unit_waiting_to_restart_is_an_issue_however_slow_the_loop(self):
        unit = {"name": "sync.service", "scope": "user", "kind": "systemd", "state": "running", "detail": "auto-restart", "restarts": 1}
        found = find_issues([{"id": "atlas", "name": "Atlas", "online": True, "services": [unit, {**unit, "name": "ok.service", "detail": "running"}]}])
        self.assertEqual([issue["title"] for issue in found.values()], ["sync.service keeps restarting"])

    @patch("homelab.server.collect_host")
    def test_remote_failure_preserves_last_success_and_marks_offline(self, collect):
        good = snapshot()["hosts"][0]
        good["id"] = "test"
        bad = {"id": "test", "online": False, "error": "Offline", "collectedAt": None,
               "interfaces": [], "services": [], "schedules": [], "backups": [], "disks": []}
        collect.side_effect = [good, bad]
        store = Store({"hosts": [{"id": "test"}]})
        store.update()
        store.update()
        host = json.loads(store.read())["hosts"][0]
        self.assertFalse(host["online"])
        self.assertEqual(host["services"], good["services"])
        self.assertEqual(host["collectedAt"], good["collectedAt"])
        self.assertEqual(host["error"], "Offline")

    @patch("homelab.server.subprocess.run")
    def test_ssh_options_cannot_be_injected_via_target(self, run):
        host = collect_host({"id": "test", "ssh": "-oProxyCommand=bad"})
        self.assertFalse(host["online"])
        run.assert_not_called()


class ActionTests(unittest.TestCase):
    def store(self, history=None):
        store = Store({"hosts": [{"id": "atlas", "local": True}], "actions": [
            {"host": "atlas", "scope": "container", "names": ["web"], "verbs": ["restart", "start"]},
            {"host": "atlas", "scope": "user", "names": ["sync.service"], "verbs": ["start"]}]}, history=history)
        store.value["hosts"] = [{"id": "atlas", "name": "Atlas", "online": True, "services": [
            {"name": "web", "scope": "container", "kind": "docker", "state": "running"},
            {"name": "db", "scope": "container", "kind": "docker", "state": "running"},
            {"name": "sync.service", "scope": "user", "kind": "systemd", "state": "stopped"}]}]
        return store

    @patch("homelab.actions.subprocess.run")
    def test_only_allowlisted_verbs_run_and_only_when_they_apply(self, run):
        run.return_value.returncode, run.return_value.stderr = 0, ""
        with tempfile.TemporaryDirectory() as directory:
            history = History(directory + "/history.sqlite3")
            store = self.store(history)

            def request(name, scope, verb):
                return store.actions.request({"selection": {"host": "atlas", "name": name, "scope": scope}, "verb": verb}, "test")

            self.assertEqual(request("web", "container", "restart"), {"ok": True, "detail": ""})
            run.assert_called_once_with(["docker", "restart", "--", "web"], capture_output=True, text=True, timeout=120)
            request("sync.service", "user", "start")
            self.assertEqual(run.call_args.args[0], ["systemctl", "--user", "start", "--", "sync.service"])
            for name, scope, verb, status in (("db", "container", "restart", 403), ("web", "container", "stop", 403),
                                              ("web", "container", "start", 409), ("gone", "container", "restart", 403)):
                with self.assertRaises(ActionError) as caught:
                    request(name, scope, verb)
                self.assertEqual(caught.exception.status, status)
            self.assertEqual(run.call_count, 2)
            self.assertEqual(history.query("atlas", "services", "web", "container")["events"][0]["state"], "restart by test")
            self.assertTrue(store.wake.is_set())
            history.db.close()

    def test_config_cannot_reach_remote_hosts_system_units_or_other_verbs(self):
        for entry in ({"host": "vault", "scope": "container", "names": ["web"], "verbs": ["restart"]},
                      {"host": "atlas", "scope": "system", "names": ["sync.service"], "verbs": ["restart"]},
                      {"host": "atlas", "scope": "container", "names": ["web"], "verbs": ["rm"]}):
            with self.assertRaises(ValueError):
                Store({"hosts": [{"id": "atlas", "local": True}, {"id": "vault", "ssh": "vault"}], "actions": [entry]})

    @patch("homelab.actions.subprocess.run")
    def test_http_action_requires_the_dashboard_request_shape(self, run):
        run.return_value.returncode, run.return_value.stderr = 0, ""
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(self.store()))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:" + str(server.server_port)
        body = json.dumps({"selection": {"host": "atlas", "name": "web", "scope": "container"}, "verb": "restart"}).encode()
        headers = {"Content-Type": "application/json", "Origin": base, "Cookie": "yagura_viewer=" + "a" * 64}
        try:
            with self.assertRaises(HTTPError) as caught:
                urlopen(Request(base + "/api/action", data=body, headers=headers))
            self.assertEqual(caught.exception.code, 403)
            caught.exception.close()
            run.assert_not_called()
            with urlopen(Request(base + "/api/action", data=body, headers={**headers, "X-Yagura-Action": "1"})) as response:
                self.assertEqual(json.load(response), {"ok": True, "detail": ""})
        finally:
            server.shutdown()
            server.server_close()

class HTTPAndSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        store = Store({"hosts": []}, demo=True)
        store.update()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(store))
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = "http://127.0.0.1:" + str(cls.server.server_port)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def test_demo_api_and_security_headers(self):
        with urlopen(self.base + "/api/snapshot") as response:
            data = json.load(response)
            self.assertTrue(data["demo"])
            self.assertEqual(len(data["hosts"]), 2)
            self.assertIn("topology", data)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])

    def test_detail_supports_stacks_and_rejects_uninventoried_entities(self):
        with urlopen(self.base + "/api/detail?host=atlas&category=services&name=offsite-sync.service&scope=system") as response:
            data = json.load(response)
            self.assertEqual(data["item"]["state"], "failed")
            self.assertEqual(data["diagnostics"]["fields"]["ExecMainStatus"], "1")
        with urlopen(self.base + "/api/detail?host=atlas&category=stacks&name=stack:atlas:media&scope=stack") as response:
            data = json.load(response)
            self.assertEqual(data["item"]["id"], "stack:atlas:media")
            self.assertTrue(len(data["diagnostics"]["neighbors"]) >= 1)
        with self.assertRaises(HTTPError) as caught:
            urlopen(self.base + "/api/detail?host=atlas&category=services&name=not-allowed.service&scope=system")
        self.assertEqual(caught.exception.code, 404)

    def test_non_web_files_and_post_are_not_exposed(self):
        for path, method, expected in [("/config.json", "GET", 404), ("/../homelab/server.py", "GET", 404),
                                       ("/config.json", "HEAD", 404), ("/api/snapshot", "POST", 501)]:
            with self.subTest(path=path, method=method), self.assertRaises(HTTPError) as caught:
                urlopen(Request(self.base + path, method=method))
            self.assertEqual(caught.exception.code, expected)

    def test_web_csp_and_public_repo_privacy(self):
        root = Path(__file__).resolve().parent.parent
        html = (root / "web" / "index.html").read_text()
        js = (root / "web" / "app.js").read_text()
        self.assertIsNone(re.search(r"style=|\.style\.", html + "\n" + js))
        private_ip = re.compile(r"\b(?:10\.254\.254\.|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.)\d+")
        for sub in ("homelab", "web", "tests"):
            for path in (root / sub).rglob("*"):
                if path.is_file() and "__pycache__" not in path.parts and path.resolve() != Path(__file__).resolve():
                    self.assertIsNone(private_ip.search(path.read_text()), f"Private IP leaked in {path}")


if __name__ == "__main__":
    unittest.main()
