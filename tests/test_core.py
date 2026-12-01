import json
import subprocess
import threading
import tempfile
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from homelab import collector
from homelab.demo import snapshot
from homelab.server import Store, collect_host, handler_for
from homelab.history import History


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

    @patch("homelab.collector.run")
    def test_systemd_results_and_microsecond_timestamps(self, run):
        run.side_effect = [
            "Id=backup.service\nDescription=Archive\nActiveState=inactive\nSubState=dead\nResult=success\nExecMainExitTimestamp=Tue 2026-01-01 01:00:00 UTC\n\n"
            "Id=bad.service\nDescription=Failed job\nActiveState=failed\nSubState=failed\nResult=exit-code\n",
            '[{"unit":"backup.timer","activates":"backup.service","next":1760000000000000,"last":18446744073709551615}]',
        ]
        services, timers = collector.systemd("system", [])
        self.assertEqual([s["state"] for s in services], ["stopped", "failed"])
        self.assertEqual(services[0]["result"], "success")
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

    @patch("homelab.server.collect_host")
    def test_remote_failure_preserves_last_success_and_marks_offline(self, collect):
        good = snapshot()["hosts"][0]
        good["id"] = "test"
        bad = {"id": "test", "online": False, "error": "Offline", "collectedAt": None,
               "services": [], "schedules": [], "backups": [], "disks": []}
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


class HTTPTests(unittest.TestCase):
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
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])

    def test_detail_is_limited_to_inventory_entities(self):
        with urlopen(self.base + "/api/detail?host=atlas&category=services&name=offsite-sync.service&scope=system") as response:
            data = json.load(response)
            self.assertEqual(data["item"]["state"], "failed")
            self.assertEqual(data["diagnostics"]["fields"]["ExecMainStatus"], "1")
        with self.assertRaises(HTTPError) as caught:
            urlopen(self.base + "/api/detail?host=atlas&category=services&name=not-allowed.service&scope=system")
        self.assertEqual(caught.exception.code, 404)

    def test_non_web_files_and_post_are_not_exposed(self):
        for path, method, expected in [("/config.json", "GET", 404), ("/../homelab/server.py", "GET", 404),
                                       ("/config.json", "HEAD", 404), ("/api/snapshot", "POST", 501)]:
            with self.subTest(path=path, method=method), self.assertRaises(HTTPError) as caught:
                urlopen(Request(self.base + path, method=method))
            self.assertEqual(caught.exception.code, expected)


if __name__ == "__main__":
    unittest.main()
