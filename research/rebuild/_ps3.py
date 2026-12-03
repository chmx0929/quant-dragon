# -*- coding: utf-8 -*-
from pathlib import Path
p = Path("research/rebuild/topdown_v9.py")
s = p.read_text(encoding="utf-8")
if "--second-entry-days" in s:
    print("arg already"); raise SystemExit(0)
s = s.replace('    ap.add_argument("--role",',
              '    ap.add_argument("--second-entry-days", type=int, default=0, help="二次上车：突破后 N 日内回踩MA7不破且再放量")\n    ap.add_argument("--role",', 1)
p.write_text(s, encoding="utf-8")
print("arg added:", "--second-entry-days" in s)