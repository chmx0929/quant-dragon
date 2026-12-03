# -*- coding: utf-8 -*-
from pathlib import Path
p = Path("scripts/funnel_v7.py")
s = p.read_text(encoding="utf-8")
if "⑧a" in s:
    print("already"); raise SystemExit(0)
anchor = '    steps.append(("⑧ 板块ETF站上MA7", len(sec_ok), sec_ok))'
block = '''    # ⑧a 个股 20 日量能：上涨日成交量 > 下跌日成交量
    def _updn(c):
        s_ = ind.get(c)
        e = etf.get(s_) if s_ else None
        if not e or not e.get("close") or len(e["close"]) < 21:
            return None
        cl = [float(x) for x in e["close"][-21:]]
        am = [float(x) for x in (e.get("amount") or e["close"])[-21:]]
        up = sum(am[k] for k in range(1, 21) if cl[k] > cl[k-1])
        dn = sum(am[k] for k in range(1, 21) if cl[k] < cl[k-1])
        return up > dn
    ok2 = []
    for c in sec_ok:
        r_ = _updn(c)
        if r_ is False:
            _why[c] = "板块20日量能不足"
            continue
        ok2.append(c)
    steps.append(("⑧a 板块20日量能↑", len(ok2), ok2))
    # ⑧b 个股：自板块低点涨幅 >= 0（用 ETF 近250日低点近似）
    ok3 = []
    for c in ok2:
        s_ = ind.get(c)
        e = etf.get(s_) if s_ else None
        if not e or not e.get("close"):
            continue
        cl = [float(x) for x in e["close"][-250:]]
        if not cl or min(cl) <= 0:
            continue
        gain = cl[-1] / min(cl) - 1
        if gain < 0:
            _why[c] = f"板块低点涨幅{gain*100:+.1f}%"
            continue
        ok3.append(c)
    steps.append(("⑧b 板块低点涨幅≥0", len(ok3), ok3))
'''
s = s.replace(anchor, block + anchor, 1)
p.write_text(s, encoding="utf-8")
print("added 8a/8b")
