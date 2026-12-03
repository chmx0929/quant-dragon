# -*- coding: utf-8 -*-
from pathlib import Path
p = Path("research/rebuild/topdown_v9.py")
s = p.read_text(encoding="utf-8")
if "--role" in s:
    print("already")
    raise SystemExit(0)

s = s.replace('    ap.add_argument("--breakout-mode",',
              '    ap.add_argument("--role", default="none", choices=("none", "leader", "core", "elastic"))\n    ap.add_argument("--breakout-mode",', 1)

anchor = '                if a.rank == "conc":'
block = (
'                if a.role != "none":\n'
'                    _mvj = (MV.get(d) or {}).get(c)\n'
'                    _sv = sec_strength.get(s, np.full(n_d, np.nan))[i]\n'
'                    _sv = float(_sv) if np.isfinite(_sv) else -9.0\n'
'                    if a.role == "leader":\n'
'                        _rk = -float(A[i, j] or 0)\n'
'                    elif a.role == "elastic":\n'
'                        _rk = float(_mvj) if _mvj else 1e9\n'
'                    else:\n'
'                        _mvlist = sorted(float(x) for x in ((MV.get(d) or {}).get(y) for y in sectors.get(s, [])) if x)\n'
'                        _med = _mvlist[len(_mvlist)//2] if _mvlist else 0.0\n'
'                        _rk = abs(float(_mvj) - _med) if _mvj else 1e9\n'
'                    _key = (_sv, _rk, gain_since_low)\n'
'                elif a.rank == "conc":'
)
assert anchor in s
s = s.replace(anchor, block, 1)
p.write_text(s, encoding="utf-8")
print("role added")
