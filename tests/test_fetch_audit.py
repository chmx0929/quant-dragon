# -*- coding: utf-8 -*-
"""因子覆盖率审计测试（离线，不联网）。"""
import contextlib
import io
import json
import pickle
import tempfile
import unittest
from pathlib import Path

import numpy as np

import scripts.fetch_ts_factors as F


class FetchAuditTests(unittest.TestCase):
    def test_audit_ready(self):
        old_p, old_r = F.PARTIAL, F.RAW
        try:
            with tempfile.TemporaryDirectory() as d:
                F.PARTIAL = Path(d) / "partial.pkl"
                F.RAW = Path(d) / "raw"
                F.RAW.mkdir()
                F.PARTIAL.write_bytes(pickle.dumps({
                    "dates": ["20260130"], "factors": ["f1"],
                    "mat": np.zeros((1, 1, 1), dtype=np.float32),
                    "done": [(0, 0)], "codes": ["x"],
                }))
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = F.audit()
                out = json.loads(buf.getvalue())
                self.assertEqual(rc, 0)
                self.assertTrue(out["panel_ready"])
                self.assertEqual(out["missing"], 0)
        finally:
            F.PARTIAL, F.RAW = old_p, old_r


if __name__ == "__main__":
    unittest.main()
