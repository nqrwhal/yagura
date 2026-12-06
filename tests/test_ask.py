import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from homelab.server import Store, handler_for
from homelab.ask import AskError


class AskTests(unittest.TestCase):
    def setUp(self):
        self.store = Store({"hosts": []}, demo=True)
        self.store.update()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(self.store))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:" + str(self.server.server_port)
        with urlopen(self.base + "/api/snapshot") as response:
            self.cookie = response.headers["Set-Cookie"].split(";")[0]
            self.assertNotIn("token", response.read().decode().lower())
        self.body = {"selection": {"host": "atlas", "category": "services", "name": "offsite-sync.service", "scope": "system"},
                     "message": "Why?", "conversation": "a" * 36}

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def post(self, body=None, **headers):
        return urlopen(Request(self.base + "/api/ask", data=json.dumps(body or self.body).encode(), headers={
            "Content-Type": "application/json", "X-Yagura-Ask": "1", "Origin": self.base, "Cookie": self.cookie, **headers}))

    def test_demo_is_explicit_and_sources_are_local(self):
        with self.post() as response:
            answer = json.load(response)
        self.assertTrue(answer["demo"])
        self.assertIn("Demo fixture", answer["answer"])
        self.assertEqual(answer["sources"][0]["view"], "summary")

    def test_cross_origin_missing_cookie_and_oversize_are_rejected(self):
        for headers, code in [({"Origin": "https://other.invalid"}, 403), ({"Cookie": ""}, 403),
                              ({"X-Yagura-Ask": ""}, 403), ({"Content-Type": "text/plain"}, 415)]:
            with self.subTest(headers=headers), self.assertRaises(HTTPError) as caught:
                self.post(**headers)
            self.assertEqual(caught.exception.code, code)
        with self.assertRaises(HTTPError) as caught:
            self.post({**self.body, "message": "x" * 13000})
        self.assertEqual(caught.exception.code, 413)

    def test_demo_includes_recorded_description_when_purpose_is_missing(self):
        self.body["selection"].update(name="homepage", scope="container")
        with self.post() as response:
            answer = json.load(response)
        self.assertIn("Internal homelab bookmark and status landing page", answer["answer"])
        self.assertNotIn("Purpose is not recorded", answer["answer"])

    def test_browser_cannot_choose_destination_or_forge_inventory(self):
        for body, code in [({**self.body, "url": "http://other.invalid"}, 400),
                           ({**self.body, "selection": {**self.body["selection"], "name": "absent.service"}}, 404)]:
            with self.assertRaises(HTTPError) as caught:
                self.post(body)
            self.assertEqual(caught.exception.code, code)

    def test_proxy_keeps_token_server_side_and_binds_sessions_to_viewer(self):
        seen = []
        class Backend(BaseHTTPRequestHandler):
            def do_POST(self):
                seen.append((self.headers.get("Authorization"), json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"answer":"observed"}')
            def log_message(self, *args):
                pass
        backend = ThreadingHTTPServer(("127.0.0.1", 0), Backend)
        worker = threading.Thread(target=backend.serve_forever, daemon=True)
        worker.start()
        try:
            self.store.demo = False
            self.store.config["ask"] = {"url": "http://127.0.0.1:" + str(backend.server_port) + "/api/v1/homelab/ask"}
            with patch.dict(os.environ, {"YAGURA_ASK_TOKEN": "never-in-browser"}):
                for viewer in ["viewer-a", "viewer-a", "viewer-b"]:
                    self.assertNotIn("never-in-browser", json.dumps(self.store.ask.reply(self.body, viewer)))
            self.assertEqual(seen[0][0], "Bearer never-in-browser")
            self.assertEqual(seen[0][1]["sessionId"], seen[1][1]["sessionId"])
            self.assertNotEqual(seen[0][1]["sessionId"], seen[2][1]["sessionId"])
        finally:
            backend.shutdown()
            backend.server_close()
            worker.join()
