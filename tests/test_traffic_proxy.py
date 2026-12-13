import importlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient


SERIES = b'{"bucket_seconds":1200,"buckets":[1200],"sources":{},"total":{"a_to_b":[0],"b_to_a":[0]}}'
SOURCES = b'[{"name":"ropione-ccb2","label":"ROPIONE","created_at":1,"last_seen":1200}]'
BAD_HOURS = b'{"detail":[{"loc":["query","hours"],"msg":"Ensure this is at least 1"}]}'


class StatStub(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        self.server.requests.append((self.path, self.headers))
        url = urlsplit(self.path)
        args = parse_qs(url.query)
        mime = "application/json"
        if args.get("test") == ["redirect"]:
            status, body = 302, b"{}"
        elif args.get("test") == ["wrong-type"]:
            status, body, mime = 200, b"<html>not statistics</html>", "text/html"
        elif url.path == "/api/series" and args.get("hours") == ["0"]:
            status, body = 422, BAD_HOURS
        elif url.path == "/api/series":
            status, body = 200, SERIES
        elif url.path == "/api/sources":
            status, body = 200, SOURCES
        else:
            status, body = 404, b"{}"
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        if status == 302:
            self.send_header("Location", "/unexpected")
        self.end_headers()
        self.wfile.write(body)


class TrafficProxyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        cls.stat = ThreadingHTTPServer(("127.0.0.1", 0), StatStub)
        cls.stat.requests = []
        stat_thread = threading.Thread(target=cls.stat.serve_forever)
        stat_thread.start()
        cls.addClassCleanup(cls.stat.server_close)
        cls.addClassCleanup(stat_thread.join)
        cls.addClassCleanup(cls.stat.shutdown)
        env = patch.dict(os.environ, {"BUDAI_HC_DB": str(cls.root / "test.db"),
                                     "BUDAI_PREVIEW_DIR": str(cls.root / "previews")})
        env.start()
        cls.addClassCleanup(env.stop)
        cls.module = importlib.import_module("app")

    def setUp(self):
        self.stat.requests.clear()
        origin = patch.object(self.module, "STAT_URL", f"http://127.0.0.1:{self.stat.server_port}")
        origin.start()
        self.addCleanup(origin.stop)
        self.client = TestClient(self.module.app)
        self.addCleanup(self.client.close)

    def test_public_get_forwards_series_and_source_shape_without_client_identity(self):
        response = self.client.get("/api/stat/series?source=a%2Fb&hours=5&hours=6", headers={
            "Authorization": "Bearer private-dashboard-token", "Cookie": "private-owner-cookie=value",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, SERIES)
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        self.assertEqual(response.headers.get("Content-Type"), "application/json")
        path, headers = self.stat.requests[-1]
        self.assertEqual(path, "/api/series?source=a%2Fb&hours=5&hours=6")
        self.assertNotIn("Authorization", headers)
        self.assertNotIn("Cookie", headers)
        self.assertEqual(self.client.get("/api/stat/sources").content, SOURCES)

    def test_invalid_camstat_query_preserves_status_and_body(self):
        response = self.client.get("/api/stat/series?hours=0")
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.content, BAD_HOURS)

    def test_redirect_or_non_json_data_returns_generic_error(self):
        result = self.client.get("/api/stat/sources?test=redirect")
        self.assertEqual(result.status_code, 502)
        self.assertEqual(len(self.stat.requests), 1)
        result = self.client.get("/api/stat/sources?test=wrong-type")
        self.assertEqual(result.status_code, 502)
        self.assertEqual(result.json(), {"detail": "Traffic statistics unavailable"})

    def test_transport_failure_and_non_proxy_routes(self):
        with patch.object(self.module.stat_reader, "open", side_effect=TimeoutError):
            self.assertEqual(self.client.get("/api/stat/sources").status_code, 502)
        self.assertEqual(self.client.get("/api/stat/ingest").status_code, 404)
        self.assertEqual(self.client.post("/api/stat/sources").status_code, 405)
        self.assertEqual(self.stat.requests, [])

    def test_only_three_traffic_assets_accessible(self):
        asset_root = self.root / "static" / "traffic"
        asset_root.mkdir(parents=True, exist_ok=True)
        for name in self.module.TRAFFIC_SCRIPTS | {"private.html"}:
            (asset_root / name).write_text("test file")
        (self.root / "static" / "operator.html").write_text("private operator template")
        with patch.object(self.module, "ROOT", self.root):
            for name in self.module.TRAFFIC_SCRIPTS:
                response = self.client.get(f"/assets/traffic/{name}")
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.headers["Content-Type"].startswith("application/javascript"))
            self.assertEqual(self.client.get("/assets/traffic/private.html").status_code, 404)
            self.assertEqual(self.client.get("/assets/traffic/operator.html").status_code, 404)
            self.assertEqual(self.client.get("/assets/traffic/%2E%2E%2Foperator.html").status_code, 404)
            self.assertEqual(self.client.get("/static/operator.html").status_code, 404)
            self.assertEqual(self.client.get("/static/index.html").status_code, 404)


if __name__ == "__main__":
    unittest.main()
