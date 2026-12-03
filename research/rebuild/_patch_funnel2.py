# -*- coding: utf-8 -*-
from pathlib import Path
p = Path("scripts/funnel_v7.py")
s = p.read_text(encoding="utf-8")
if "⑧ 板块ETF站上MA7" in s:
    print("already"); raise SystemExit(0)
anchor = '    print(f"=== v7 选股漏斗 · 基准日 {d} ===")'
block = '''    # ⑧⑨ 板块层：所属行业 ETF 站上 MA7 + 近5日涨幅≥MIN_SEC_RET5
    ind = {}
    try:
        ind = pickle.loads((ROOT / "research" / "selection_lab" / "industry_map.pkl").read_bytes())
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] 行业映射读取失败：{exc}", file=sys.stderr)
    etf = pickle.loads((ROOT / "data" / "etf" / "industry_etf.pkl").read_bytes())
    sec_ok, sec_5d, _why = [], [], {}
    for c in c7:
        s_ = ind.get(c)
        e = etf.get(s_) if s_ else None
        if not e or not e.get("close"):
            _why[c] = "无行业ETF"
            continue
        cl = [float(x) for x in e["close"]]
        if len(cl) < 7:
            _why[c] = "ETF数据不足"
            continue
        ma7e = sum(cl[-7:]) / 7
        above = cl[-1] > ma7e
        s5 = (cl[-1] / cl[-6] - 1) * 100 if len(cl) >= 6 else 0.0
        if not above:
            _why[c] = f"{s_}ETF跌破MA7"
            continue
        if s5 < V7.MIN_SEC_RET5:
            _why[c] = f"{s_}5日{s5:+.2f}%<{V7.MIN_SEC_RET5}%"
            continue
        sec_5d.append(c)
        sec_ok.append(c)
    steps.append(("⑧ 板块ETF站上MA7", len(sec_ok), sec_ok))
    steps.append((f"⑨ 板块5日≥{V7.MIN_SEC_RET5}%", len(sec_ok), sec_ok))
    # ⑩ 概念层：仅牛市强制（个股须属于≥1个多头排列概念）
    idx_cl = [float((mkt.get(x) or {}).get("000001.SH", {}).get("close") or float("nan")) for x in days[max(0, i - 30):i + 1]]
    idx_cl = [x for x in idx_cl if x == x]
    mkt_bull = False
    if len(idx_cl) >= 8:
        ma7i = sum(idx_cl[-7:]) / 7
        mkt_bull = idx_cl[-1] > ma7i
    conc = {}
    try:
        conc = pickle.loads((ROOT / "data" / "ths" / "concept_daily.pkl").read_bytes())
    except Exception:  # noqa: BLE001
        conc = {}
    conc_bull = {}
    for nm, v in conc.items():
        cl = v.get("close") or []
        if len(cl) < 56:
            continue
        m7 = sum(cl[-7:]) / 7; m28 = sum(cl[-28:]) / 28; m56 = sum(cl[-56:]) / 56
        conc_bull[nm] = (m7 > m28 > m56)
    mem = {}
    try:
        mem = pickle.loads((ROOT / "data" / "backtest" / "cache" / "ths_narrow_739.pkl").read_bytes())
    except Exception:  # noqa: BLE001
        mem = {}
    code_conc = {}
    for nm, cs in mem.items():
        if nm not in conc_bull:
            continue
        for c in cs:
            code_conc.setdefault(c, []).append(nm)
    final = []
    for c in sec_ok:
        if mkt_bull:
            cl = code_conc.get(c) or []
            if not any(conc_bull.get(nm) for nm in cl):
                _why[c] = "无多头概念"
                continue
        final.append(c)
    steps.append(("⑩ 概念多头排列(牛市)", len(final), final))
    steps.append(("⑪ 取最强1只", min(1, len(final)), final[:1]))
'''
s = s.replace(anchor, block + anchor, 1)
p.write_text(s, encoding="utf-8")
print("extended funnel to 11 layers")
