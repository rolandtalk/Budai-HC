import json
import os
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch


ROOT = Path(__file__).resolve().parents[1]


class ExporterTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.rotation = self.directory / "rotation"

    def load_exporter(self, source, frame_path="/frame.jpg"):
        env = {
            "BUDAI_SOURCE_ID": source,
            "BUDAI_API_KEY": "fixture",
            "BUDAI_HC_URL": "http://localhost",
            "BUDAI_HC2_URL": "http://127.0.0.1:8102",
            "BUDAI_HC2_FRAME_PATH": frame_path,
            "BUDAI_EXPORT_DB": str(self.directory / f"{source}.sqlite3"),
            "HC2_PREVIEW_ROTATION_FILE": str(self.rotation),
        }
        with patch.dict(os.environ, env):
            return runpy.run_path(str(ROOT / "deploy/budai-exporter"))

    def read_pending(self, connection):
        return json.loads(connection.execute(
            "SELECT payload FROM outbox ORDER BY rowid DESC LIMIT 1"
        ).fetchone()["payload"])

    def test_worker_health_and_rotation(self):
        for source in ("ropione-ccb2", "ropi-ccb3"):
            with self.subTest(source=source):
                exporter = self.load_exporter(source)
                connection = exporter["connect"]()
                self.addCleanup(connection.close)
                self.rotation.write_text("180\n")
                exporter["enqueue"](connection, {"status": "running", "remote_camera": {"online": False}})
                payload = self.read_pending(connection)
                self.assertTrue(payload["camera_online"])
                self.assertEqual(payload["preview_rotation"], 180)

                self.rotation.write_text("0\n")
                exporter["enqueue"](connection, {"status": "waiting_for_camera", "remote_camera": {"online": True}})
                payload = self.read_pending(connection)
                self.assertFalse(payload["camera_online"])
                self.assertEqual(payload["preview_rotation"], 0)

                self.rotation.write_text("45\n")
                exporter["enqueue"](connection, {"status": "running"})
                self.assertNotIn("preview_rotation", self.read_pending(connection))

    def test_restart_replays_queued_counts(self):
        exporter = self.load_exporter("ropione-ccb2")
        connection = exporter["connect"]()
        exporter["enqueue"](connection, {"status": "running", "counts": {"a_to_b": 1, "b_to_a": 2}})

        def offline(_path, _payload):
            raise ConnectionError("simulated link loss")

        exporter["flush"].__globals__["post_json"] = offline
        with self.assertRaises(ConnectionError):
            exporter["flush"](connection)
        connection.close()

        reopened = exporter["connect"]()
        self.addCleanup(reopened.close)
        delivered = []
        exporter["flush"].__globals__["post_json"] = lambda path, payload: delivered.append((path, payload))
        exporter["flush"](reopened)
        self.assertEqual(delivered[0][0], "/api/edge/report")
        self.assertEqual(delivered[0][1]["a_to_b"], 1)
        self.assertEqual(delivered[0][1]["b_to_a"], 2)
        self.assertEqual(reopened.execute("SELECT count(*) FROM outbox").fetchone()[0], 0)

    def test_offline_camera_skips_preview_upload(self):
        exporter = self.load_exporter("ropione-ccb2")
        connection = exporter["connect"]()
        self.addCleanup(connection.close)
        namespace = exporter["run"].__globals__

        def finish_iteration(_seconds):
            raise StopIteration

        calls = []
        namespace.update(
            connect=lambda: connection,
            get_json=lambda _url: {"status": "waiting_for_camera"},
            post_json=lambda _route, _payload: None,
            get_bytes=lambda url: calls.append(url),
            time=SimpleNamespace(monotonic=lambda: 0, time=lambda: 1, strftime=lambda _: "test", sleep=finish_iteration),
        )
        with self.assertRaises(StopIteration):
            exporter["run"]()
        self.assertEqual(calls, [])

    def test_uses_frame_matched_to_recognition_boxes(self):
        get_preview = self.load_exporter("ropione-ccb2")["get_preview"]
        jpeg = b"\xff\xd8matched\xff\xd9"
        get_bytes = Mock(return_value=jpeg)
        with patch.dict(get_preview.__globals__, {"get_bytes": get_bytes}):
            self.assertEqual(get_preview(), jpeg)
        get_bytes.assert_called_once_with("http://127.0.0.1:8102/budai-frame.jpg", timeout=3)

    def test_falls_back_to_raw_frame_when_match_is_unavailable(self):
        get_preview = self.load_exporter("ropione-ccb2")["get_preview"]
        jpeg = b"\xff\xd8raw\xff\xd9"
        for failure in (TimeoutError(), b"not a JPEG"):
            with self.subTest(failure=type(failure).__name__):
                get_bytes = Mock(side_effect=[failure, jpeg])
                with patch.dict(get_preview.__globals__, {"get_bytes": get_bytes}):
                    self.assertEqual(get_preview(), jpeg)
                self.assertEqual(get_bytes.call_args_list, [
                    call("http://127.0.0.1:8102/budai-frame.jpg", timeout=3),
                    call("http://127.0.0.1:8102/frame.jpg"),
                ])

    def test_custom_frame_path_does_not_request_matched_frame(self):
        get_preview = self.load_exporter("ropione-ccb2", "/custom.jpg")["get_preview"]
        get_bytes = Mock(return_value=b"\xff\xd8\xff\xd9")
        with patch.dict(get_preview.__globals__, {"get_bytes": get_bytes}):
            get_preview()
        get_bytes.assert_called_once_with("http://127.0.0.1:8102/custom.jpg")
