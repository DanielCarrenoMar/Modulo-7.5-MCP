"""Pruebas unitarias y de integración HTTP para el pairing implícito del bridge MCP."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import server


class PairingAndOriginTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.orig_pairing_store = server._pairing_store
        server._pairing_store = server.PairingStore(Path(self.tmp_dir.name) / "paired.json")
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.BridgeHandler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.port}"

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        server._pairing_store = self.orig_pairing_store
        self.tmp_dir.cleanup()

    def test_allowed_origins(self) -> None:
        self.assertTrue(server.is_allowed_origin("https://dev-modulo-7-5-web.danielcm.workers.dev/"))
        self.assertTrue(server.is_allowed_origin("https://modulo-7-5-web.danielcm.workers.dev"))
        self.assertTrue(server.is_allowed_origin("http://localhost:5173"))
        self.assertTrue(server.is_allowed_origin("http://127.0.0.1:4173"))
        self.assertFalse(server.is_allowed_origin("https://evil.example.com"))
        self.assertFalse(server.is_allowed_origin("https://modulo-7-5-web.danielcm.workers.dev.evil.com"))

    def test_rejects_disallowed_origin_with_403(self) -> None:
        req = Request(f"{self.base_url}/health", headers={"Origin": "https://evil.example.com"})
        with self.assertRaises(HTTPError) as ctx:
            urlopen(req)
        self.assertEqual(ctx.exception.code, 403)

    def test_requires_auth_before_pairing_and_allows_after_implicit_pair(self) -> None:
        req_unauth = Request(
            f"{self.base_url}/active-document",
            headers={"Origin": "https://modulo-7-5-web.danielcm.workers.dev"},
        )
        with self.assertRaises(HTTPError) as ctx:
            urlopen(req_unauth)
        self.assertEqual(ctx.exception.code, 401)

        pair_req = Request(
            f"{self.base_url}/pair",
            data=json.dumps({"client_id": "browser-1"}).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Origin": "https://modulo-7-5-web.danielcm.workers.dev",
            },
        )
        with urlopen(pair_req) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(
                resp.headers.get("Access-Control-Allow-Origin"),
                "https://modulo-7-5-web.danielcm.workers.dev",
            )
            pair_data = json.loads(resp.read().decode("utf-8"))
        token = pair_data["token"]
        self.assertTrue(token)

        auth_req = Request(
            f"{self.base_url}/active-document",
            headers={
                "Origin": "https://dev-modulo-7-5-web.danielcm.workers.dev",
                "Authorization": f"Bearer {token}",
            },
        )
        with urlopen(auth_req) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertIn("has_document", data)


if __name__ == "__main__":
    unittest.main()
