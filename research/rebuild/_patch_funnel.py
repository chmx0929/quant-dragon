# -*- coding: utf-8 -*-
from pathlib import Path
p = Path("scripts/funnel_v7.py")
s = p.read_text(encoding="utf-8")
if "codes" in s and "单只" in s:
    print("already"); raise SystemExit(0)
# 1) steps 记录代码列表
s = s.replace('    steps = [("① 主板非ST", len(codes))]', '    steps = [("① 主板非ST", len(codes), codes)]')
s = s.replace('steps.append(("② 成交额≥5000万", len(c2)))', 'steps.append(("② 成交额≥5000万", len(c2), c2))')
s = s.replace('steps.append((f"③ 市值≤{V7.MAX_MV_YI:.0f}亿", len(c3)))', 'steps.append((f"③ 市值≤{V7.MAX_MV_YI:.0f}亿", len(c3), c3))')
s = s.replace('steps.append(("④ 收盘>MA28", len(c4)))', 'steps.append(("④ 收盘>MA28", len(c4), c4))')
s = s.replace('steps.append(("⑤ 上穿MA7", len(c5)))', 'steps.append(("⑤ 上穿MA7", len(c5), c5))')
s = s.replace('steps.append((f"⑥ 涨幅>{V7.PCT_B}%", len(c6)))', 'steps.append((f"⑥ 涨幅>{V7.PCT_B}%", len(c6), c6))')
s = s.replace('steps.append((f"⑦ 量比>{V7.VOL_B}", len(c7)))', 'steps.append((f"⑦ 量比>{V7.VOL_B}", len(c7), c7))')
# 2) JSON 输出带 codes（个位数时）
s = s.replace('"layers": [{"name": n, "left": v} for n, v in steps]',
              '"layers": [{"name": n, "left": v, "codes": (names_list(x) if v < 10 else [])} for n, v, x in steps]')
s = s.replace('    out = ROOT / "reports" / "funnel_v7.json"',
              '    def names_list(cs):\n        return [f"{names.get(x, x)}({x})" for x in cs]\n    out = ROOT / "reports" / "funnel_v7.json"')
# 3) 打印时个位数列出
s = s.replace("""    for name, n in steps:
        cut = "" if prev is None else f"  -{prev - n}"
        print(f"{name:<18} {n:>5}{cut}")
        prev = n""",
"""    for name, n, cs in steps:
        cut = "" if prev is None else f"  -{prev - n}"
        print(f"{name:<18} {n:>5}{cut}")
        if n < 10:
            print("      " + "、".join(names_list(cs)))
        prev = n""")
p.write_text(s, encoding="utf-8")
print("patched")
