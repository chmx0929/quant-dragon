# -*- coding: utf-8 -*-
from pathlib import Path
p = Path("research/rebuild/topdown_v9.py")
s = p.read_text(encoding="utf-8")
if "second_entry_days" in s:
    print("already"); raise SystemExit(0)
old = '                    elif cross and A[i, j] > 1.0*vma5[i, j]:'
new = ('                    elif (a.second_entry_days > 0 and np.isfinite(ma28[i, j])\n'
       '                          and C[i, j] > ma7[i, j] and C[i, j] > ma28[i, j]\n'
       '                          and L[i, j] <= ma7[i, j]*1.01\n'
       '                          and A[i, j] > a.vol_b*vma5[i, j]\n'
       '                          and 0 < P[i, j] <= a.pct_b):\n'
       '                        for _k in range(1, a.second_entry_days + 1):\n'
       '                            _bk = i - _k\n'
       '                            if _bk < 1 or not (np.isfinite(ma7[_bk, j]) and np.isfinite(ma7[_bk-1, j])):\n'
       '                                continue\n'
       '                            if (C[_bk, j] > ma7[_bk, j] and C[_bk-1, j] <= ma7[_bk-1, j]\n'
       '                                    and P[_bk, j] > a.pct_b):\n'
       '                                btype = "B"\n'
       '                                break\n'
       '                    elif cross and A[i, j] > 1.0*vma5[i, j]:')
if old not in s:
    print("MISS")
else:
    s = s.replace(old, new, 1)
    p.write_text(s, encoding="utf-8")
    print("patched")