# -*- coding: utf-8 -*-
from pathlib import Path
p = Path("research/rebuild/topdown_v9.py")
s = p.read_text(encoding="utf-8")
old = "                        _mvlist = sorted(float(x) for x in ((MV.get(d) or {}).get(y) for y in sectors.get(s, [])) if x)"
new = "                        _mvlist = sorted(float(x) for x in ((MV.get(d) or {}).get(y) for y in cs) if x)"
if new in s:
    print("already fixed")
else:
    assert old in s, "anchor missing"
    s = s.replace(old, new, 1)
    p.write_text(s, encoding="utf-8")
    print("median source fixed -> cs")
