import json
import os
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


class PreviewRotationTest(unittest.TestCase):
    def test_only_new_explicit_rotation_updates_each_station(self):
        with TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {
                "BUDAI_HC_DB": str(Path(tmp) / "test.db"),
                "BUDAI_PREVIEW_DIR": str(Path(tmp) / "previews"),
                "BUDAI_EDGE_KEYS_JSON": json.dumps({"ropione-ccb2": "test-key", "ropi-ccb3": "test-key"}),
                "BUDAI_STAT_KEYS_JSON": "{}",
            }):
                hub = runpy.run_path(str(ROOT / "app.py"))
            now = int(time.time())

            def report(source, event, observed_at, rotation=None):
                data = hub["EdgeReport"](
                    source_id=source, event_id=event, observed_at=observed_at,
                    a_to_b=0, b_to_a=0, a_to_b_delta=0, b_to_a_delta=0, people=0,
                    fps=0, camera_online=False, preview_rotation=rotation,
                )
                return hub["edge_report"](data, x_api_key="test-key")

            def angles():
                states = json.loads(hub["status"]().body)["sources"]
                return {s: states[s]["preview_rotation"] for s in ("ropione-ccb2", "ropi-ccb3")}

            report("ropione-ccb2", "ccb2-initial", now, 180)
            report("ropi-ccb3", "ropitwo-initial", now, 270)
            report("ropione-ccb2", "ccb2-old-report", now - 30, 90)
            report("ropi-ccb3", "ropitwo-no-rotation", now + 2)
            self.assertTrue(report("ropione-ccb2", "ccb2-initial", now, 90)["duplicate"])
            self.assertEqual(angles(), {"ropione-ccb2": 180, "ropi-ccb3": 270})

            report("ropi-ccb3", "ropitwo-clear-angle", now + 3, 0)
            self.assertEqual(angles(), {"ropione-ccb2": 180, "ropi-ccb3": 0})
