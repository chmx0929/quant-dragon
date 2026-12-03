# -*- coding: utf-8 -*-
"""断点保护测试：更少进度不得覆盖更多进度（2026-11-13 事故回归）。"""
import pickle
import tempfile
import unittest
from pathlib import Path

import numpy as np

import scripts.fetch_ts_factors as F


class PartialGuardTests(unittest.TestCase):
    def test_refuse_fewer_done(self):
        old = F.PARTIAL
        try:
            with tempfile.TemporaryDirectory() as d:
                F.PARTIAL = Path(d) / "partial.pkl"
                F.PARTIAL.write_bytes(pickle.dumps({
                    "mat": np.zeros((1, 1, 1), dtype=np.float32),
                    "done": [(0, 0), (0, 1), (0, 2)],
                    "dates": ["20260130"], "codes": ["x"], "factors": ["f"],
                }))
                ok = F._save_partial(np.zeros((1, 1, 1), dtype=np.float32),
                                     {(0, 0)}, ["20260130"], ["x"], ["f"], {})
                self.assertFalse(ok)
                self.assertEqual(len(pickle.loads(F.PARTIAL.read_bytes())["done"]), 3)
        finally:
            F.PARTIAL = old


if __name__ == "__main__":
    unittest.main()
