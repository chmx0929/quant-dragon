# -*- coding: utf-8 -*-
from pathlib import Path
p = Path("research/rebuild/topdown_v9.py")
s = p.read_text(encoding="utf-8")
if "tail30_cache" not in s:
    anchor = "                score = gain_since_low"
    block = ('                if _TAIL is not None and a.tail30_max >= 0:\n'
             '                    _tv = _TAIL.get(f"{d}_{c}")\n'
             '                    if _tv is not None and _tv > a.tail30_max:\n'
             '                        continue\n'
             + anchor)
    s = s.replace(anchor, block, 1)
    s = s.replace('    ap.add_argument("--role",',
                  '    ap.add_argument("--tail30-max", type=float, default=getattr(V7, "TAIL30_MAX", 0.5), help="信号日尾盘30分钟涨幅上限（%），-1 关闭")\n    ap.add_argument("--role",', 1)
    # 载入缓存
    s = s.replace("    pos = []",
                  "    _TAIL = {}\n    try:\n        import pickle as _pk\n        _tp = Path(r\"E:/quant-dragon/data/minute/tail30_cache.pkl\")\n        if _tp.exists():\n            _TAIL = _pk.loads(_tp.read_bytes())\n    except Exception:\n        _TAIL = {}\n    pos = []", 1)
    p.write_text(s, encoding="utf-8")
    print("patched:", "tail30_cache" in s or "_TAIL" in s)