import base64
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from homelab.evidence import allowed, catalog, command, inspect_evidence, read_file, redact
from homelab.server import Store


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "worker.py").write_text('def deliver():\n    retry_seconds = 30\n    return retry_seconds\n')
        (self.root / "README.md").write_text("Delivers queued notifications.\n")
        self.options = {"name": "worker.service", "scope": "user", "kind": "systemd", "action": "read", "path": "worker.py",
                        "mapping": {"root": str(self.root), "entrypoints": ["worker.py"]}}

    def test_read_has_stable_lines_digest_and_no_absolute_root(self):
        value = inspect_evidence(self.options)
        entry = value["entries"][0]
        self.assertEqual(entry["path"], "worker.py")
        self.assertEqual(entry["lines"][1], {"number": 2, "text": "    retry_seconds = 30"})
        self.assertEqual(entry["digest"], inspect_evidence(self.options)["entries"][0]["digest"])
        self.assertNotIn(str(self.root), json.dumps(value))
        self.assertEqual(inspect_evidence({**self.options, "start": 2})["entries"][0]["startLine"], 2)

    def test_traversal_absolute_symlink_hardlink_and_special_files_fail_closed(self):
        (self.root / "outside.py").symlink_to("/etc/passwd")
        (self.root / "linked").symlink_to("/etc", target_is_directory=True)
        os.link(self.root / "worker.py", self.root / "hard.py")
        os.mkfifo(self.root / "pipe.py")
        for path in ["../worker.py", "/etc/passwd", "linked/passwd.py", "outside.py", "hard.py", "pipe.py", "a\\worker.py"]:
            with self.subTest(path=path):
                value = inspect_evidence({**self.options, "path": path})
                self.assertIn("error", value)
                self.assertEqual(value["entries"], [])

    def test_secret_files_and_data_are_never_listed_read_or_searched(self):
        for path in [".env", "native.env", "credentials.json", "private-key.py", "data/state.py", ".git/config.py", "node_modules/dependency.py", "config.json"]:
            self.assertFalse(allowed(path), path)
        (self.root / "native.env").write_text("API_KEY=TOP_SECRET")
        (self.root / "config.json").write_text('{"password":"TOP_SECRET"}')
        (self.root / "private.py").write_text('api_key =\n    "TOP_SECRET"\nprint("https://private.example/token?api_key=TOP_SECRET")\n')
        value = inspect_evidence({**self.options, "path": "private.py"})
        self.assertNotIn("TOP_SECRET", json.dumps(value))
        self.assertNotIn("private.example", json.dumps(value))
        self.assertEqual(len(value["entries"][0]["lines"]), 3)
        result = inspect_evidence({**self.options, "action": "search", "path": "", "query": "TOP_SECRET"})
        self.assertEqual(result["entries"], [])

    def test_file_catalog_search_and_line_windows_are_bounded(self):
        (self.root / "huge.py").write_text("x" * 256_001)
        self.assertIn("error", inspect_evidence({**self.options, "path": "huge.py"}))
        (self.root / "many.py").write_text("needle = 1\n" * 300)
        value = inspect_evidence({**self.options, "path": "many.py"})["entries"][0]
        self.assertEqual(len(value["lines"]), 100)
        self.assertTrue(value["truncated"])
        matches = inspect_evidence({**self.options, "action": "search", "path": "", "query": "needle"})["entries"]
        self.assertEqual(matches[0]["path"], "many.py")
        self.assertEqual(len(matches[0]["lines"]), 12)
        with patch("homelab.evidence.MAX_FILES", 1):
            self.assertTrue(catalog(self.root)[1])

    def test_search_respects_exact_file_and_directory_scopes(self):
        for folder in ("one", "two"):
            (self.root / folder).mkdir()
            (self.root / folder / "worker.py").write_text("needle = 42\n")
        def search(path):
            return inspect_evidence({**self.options, "action": "search", "path": path, "query": "needle"})
        self.assertEqual([e["path"] for e in search("one/worker.py")["entries"]], ["one/worker.py"])
        self.assertEqual([e["path"] for e in search("one/")["entries"]], ["one/worker.py"])
        self.assertEqual(len(search("")["entries"]), 2)
        for unsafe in ("../", "/tmp", ".git", "data", "secrets/key.py"):
            self.assertIn("error", search(unsafe))
            self.assertEqual(search(unsafe)["entries"], [])

    @patch("homelab.evidence.command")
    def test_unit_and_logs_are_selected_read_only_and_redacted(self, run):
        run.side_effect = ["failed: password=TOP_SECRET\ntrace at /home/private/app.py:9", "[Service]\nEnvironment=API_KEY=TOP_SECRET\nExecStart=/usr/bin/app --private TOP_SECRET\nRestart=on-failure"]
        value = inspect_evidence({**self.options, "action": "context"})
        raw = json.dumps(value)
        self.assertNotIn("TOP_SECRET", raw)
        self.assertIn("/home/private/app.py:9", raw)
        self.assertIn("Restart=on-failure", raw)
        self.assertEqual(run.call_args_list[0].args[0][-1], "--unit=worker.service")
        self.assertEqual(run.call_args_list[1].args[0][-2:], ["--", "worker.service"])
        self.assertTrue(any(e["kind"] == "source" for e in value["entries"]))

    def test_source_is_unavailable_without_operator_mapping(self):
        value = inspect_evidence({**self.options, "mapping": None, "action": "tree"})
        self.assertFalse(value["available"])
        self.assertEqual(value["files"], [])

    def test_search_finds_callers_after_definitions_and_supports_continuation(self):
        (self.root / "worker.py").write_text("def failureDelay(): pass\n" + "# unrelated\n" * 48 + "failureDelay()\n")
        options = {**self.options, "action": "search", "query": "failureDelay("}
        matches = inspect_evidence(options)["entries"]
        self.assertEqual([e["startLine"] for e in matches], [1, 47])
        self.assertEqual([e["startLine"] for e in inspect_evidence({**options, "start": 40})["entries"]], [47])
        for invalid in (0, -1, True, "40", 200_001):
            self.assertIn("error", inspect_evidence({**options, "start": invalid}))

    def test_search_caps_total_windows_even_with_many_matches_in_one_file(self):
        (self.root / "worker.py").write_text(("needle()\n" + "# gap\n" * 20) * 20)
        value = inspect_evidence({**self.options, "action": "search", "query": "needle"})
        self.assertEqual(len(value["entries"]), 8)
        self.assertTrue(value["truncated"])

    def test_redaction_preserves_diagnostic_paths_and_plain_urls_not_credentials(self):
        value = redact("/srv/app/main.py https://docs.example/guide\nhttps://docs.example/path?key=opaque\nAuthorization: Bearer abcdefghijklmnop")
        self.assertIn("/srv/app/main.py", value)
        self.assertIn("https://docs.example/guide", value)
        self.assertNotIn("?key=", value)
        self.assertNotIn("abcdefghijklmnop", value)

    def test_standalone_transport_matches_local_reader(self):
        raw = base64.b64encode(json.dumps(self.options).encode()).decode()
        value = json.loads(subprocess.check_output(["python3", "-m", "homelab.evidence", raw]))
        self.assertEqual(value["entries"][0]["lines"], inspect_evidence(self.options)["entries"][0]["lines"])

    def test_command_pipe_is_bounded_without_a_shell(self):
        value = command(["python3", "-c", "print('x' * 1000000)"], limit=100)
        self.assertEqual(len(value), 100)

    def test_source_selection_is_inventory_scoped_and_roots_never_come_from_query(self):
        settings = {"id": "atlas", "local": True, "source_mappings": {"user:worker.service": self.options["mapping"]}}
        store = Store({"hosts": [settings]})
        store.value["hosts"][0].update(online=True, services=[{"name": "worker.service", "scope": "user"}])
        query = {k: [v] for k, v in {"host": "atlas", "category": "services", "name": "worker.service", "scope": "user", "action": "read", "path": "worker.py"}.items()}
        self.assertEqual(store.evidence(query)["entries"][0]["path"], "worker.py")
        self.assertIsNone(store.evidence({**query, "root": ["/etc"]}))
        self.assertIsNone(store.evidence({**query, "name": ["unrelated.service"]}))
        self.assertIsNone(store.evidence({**query, "scope": ["system"]}))
        self.assertIsNone(store.evidence({**query, "host": ["other-host"]}))
        self.assertIsNone(store.evidence({**query, "action": ["execute"]}))


if __name__ == "__main__":
    unittest.main()
