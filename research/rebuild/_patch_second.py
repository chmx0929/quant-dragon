# -*- coding: utf-8 -*-
from pathlib import Path
p = Path("research/rebuild/topdown_v9.py")
s = p.read_text(encoding="utf-8")
if "second_entry_days" in s:
    print("already"); raise SystemExit(0)
s = s.replace('    ap.add_argument("--role",',
  '    ap.add_argument("--second-entry-days", type=int, default=0, help="二次上车：突破后 N 日内回踩MA7不破且再放量")\n    ap.add_argument("--role",', 1)
old = """                    if cross and a.pct_b < P[i, j] <= a.pct_max and A[i, j] > a.vol_b*vma5[i, j]:
                        btype = "B" """
new = """                    if cross and a.pct_b < P[i, j] <= a.pct_max and A[i, j] > a.vol_b*vma5[i, j]:
                        btype = "B"
                    elif (a.second_entry_days > 0 and np.isfinite(ma28[i, j])
                          and C[i, j] > ma7[i, j] and C[i, j] > ma28[i, j]
                          and L[i, j] <= ma7[i, j]*1.01
                          and A[i, j] > a.vol_b*vma5[i, j]
                          and 0 < P[i, j] <= a.pct_b):
                        _hit = False
                        for _k in range(1, a.second_entry_days + 1):
                            _bk = i - _k
                            if _bk < 1 or not np.isfinite(ma7[_bk, j]) or not np.isfinite(ma7[_bk-1, j]):
                                continue
                            if (C[_bk, j] > ma7[_bk, j] and C[_bk-1, j] <= ma7[_bk-1, j]
                                    and P[_bk, j] > a.pct_b):
                                _hit = True
                                break
                        if _hit:
                            btype = "B" """
if old not in s:
    print("ANCHOR MISS")
else:
    s = s.replace(old, new, 1)
    p.write_text(s, encoding="utf-8")
    print("second-entry patched")