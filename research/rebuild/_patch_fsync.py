# -*- coding: utf-8 -*-
from pathlib import Path
p = Path("scripts/feishu_funnel_sync.py")
s = p.read_text(encoding="utf-8")
if "剩余个股" in s:
    print("already"); raise SystemExit(0)
s = s.replace('    rows = [["基准日", "层级", "剩余", "本层剔除"]]',
              '    rows = [["基准日", "层级", "剩余", "本层剔除", "剩余个股（个位数时列出）"]]')
s = s.replace('    rows.append([d.get("date", ""), "① 主板非ST", layers[0]["left"] if layers else "", "—"])',
              '    _c0 = "、".join(layers[0].get("codes") or []) if layers else ""\n    rows.append([d.get("date", ""), "① 主板非ST", layers[0]["left"] if layers else "", "—", _c0])')
s = s.replace('        rows.append([d.get("date", ""), layers[i]["name"], cur, prev - cur])',
              '        rows.append([d.get("date", ""), layers[i]["name"], cur, prev - cur,\n                     "、".join(layers[i].get("codes") or [])])')
s = s.replace('{"range": f"{sid}!A1:D200", "values": [[""] * 4 for _ in range(200)]}',
              '{"range": f"{sid}!A1:E200", "values": [[""] * 5 for _ in range(200)]}')
s = s.replace('{"range": f"{sid}!A1:D{len(rows)}", "values": rows}', '{"range": f"{sid}!A1:E{len(rows)}", "values": rows}')
p.write_text(s, encoding="utf-8")
print("patched sync")
