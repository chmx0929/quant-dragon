# -*- coding: utf-8 -*-
from pathlib import Path
p = Path("research/rebuild/topdown_v9.py")
s = p.read_text(encoding="utf-8")
if "--require-leader-limit" in s:
    print("already"); raise SystemExit(0)
s = s.replace('    ap.add_argument("--role",',
              '    ap.add_argument("--require-leader-limit", type=int, default=0, help="1=仅当同板块当日有涨停(龙头封板)才买")\n    ap.add_argument("--role",', 1)
anchor = '                score = gain_since_low'
block = (
'                if a.require_leader_limit and cs:\n'
'                    _lim = False\n'
'                    for _x in cs:\n'
'                        _jx = ci.get(_x)\n'
'                        if _jx is None or _x == c:\n'
'                            continue\n'
'                        _px = P[i, _jx] if _jx is not None else np.nan\n'
'                        if np.isfinite(_px) and _px >= 9.5:\n'
'                            _lim = True\n'
'                            break\n'
'                    if not _lim:\n'
'                        continue\n'
+ anchor
)
assert anchor in s
s = s.replace(anchor, block, 1)
p.write_text(s, encoding="utf-8")
print("leader-limit gate added")
