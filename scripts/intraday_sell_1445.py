#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""14:45 盘中卖点扫描（个股/板块规则）—— 预警与可选提前执行。

★ 2026-12-06：该定时任务已删除（回测不提升：994.6 vs 1047.8，−53pp），脚本保留为研究工具。

规则边界（2026-12-06 用户要求 + 回测证据）：
  · 只判个股 2/3 与板块 4/5/6；**大盘破 MA7 规则不在此执行**（维持收盘判定 → 次日开盘）；
  · 回测（107 笔基准）显示把个股/板块卖点提前到 14:45 累计约 −53pp（994.6 vs 1047.8），
    拖一天并不更亏（大盘 mean −0.06%、个股 −0.006%、板块 mean +0.29%）⇒ 本脚本定位为
    「盘中风险预警 + 可选提前执行」，20:00 exit_v7 仍是权威判定；用户可据此在 14:45 手动卖。

数据：实时价/量（腾讯） + 前复权日线缓存（MA7/5日均额） + 行业 ETF 日线（板块规则）。
输出：reports/sell_v7_1445.json；写飞书「盘中卖点」页签 + 运行日志；有触发时推送飞书。
"""
from __future__ import annotations
import argparse, json, pickle, sys
from datetime import datetime
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from config import v7 as V7  # noqa: E402

POS = ROOT / "data" / "live" / "v7_positions.json"
CACHE = ROOT / "data" / "backtest" / "cache" / "marketx_live.pkl"
ETF_PKL = ROOT / "data" / "etf" / "industry_etf.pkl"
IND = ROOT / "research" / "selection_lab" / "industry_map.pkl"
OUT = ROOT / "reports" / "sell_v7_1445.json"


def _amount_proj(cum_wan: float, frac: float) -> float:
    """实时累计成交额（万元）→ 全天预估（千元，与日线 amount 同单位）。"""
    return cum_wan * 10.0 / max(frac, 0.05)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="", help="数据日（默认今日）")
    ap.add_argument("--no-push", action="store_true")
    ap.add_argument("--positions", default=str(POS), help="持仓台账路径（测试用）")
    ap.add_argument("--out", default=str(OUT), help="输出路径（测试用）")
    a = ap.parse_args()
    now = datetime.now()
    today = a.date or now.strftime("%Y%m%d")
    frac = 0.9375  # 14:45：已交易 225/240 分钟（线性近似）
    res = {"date": today, "time": now.strftime("%H:%M:%S"), "positions": [], "sells": [],
           "excluded_rule": "大盘破MA7（维持收盘判定→次日开盘）", "note": ""}
    if not Path(a.positions).exists():
        res["note"] = "无持仓台账"
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print("[14:45] 无持仓台账，跳过")
        return 0
    pos = json.loads(Path(a.positions).read_text(encoding="utf-8")).get("positions", [])
    # 只判「今天之前买入」的持仓（T+1）
    pos = [p for p in pos if str(p.get("date") or "") < today]
    if not pos:
        res["note"] = "无持仓或均为今日新仓（T+1）"
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print("[14:45] 无持仓/均为 T+1 新仓，跳过")
        return 0
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    days = sorted(mkt)
    i = len(days) - 1
    etf = pickle.loads(ETF_PKL.read_bytes())
    ind = pickle.loads(IND.read_bytes())
    # 取实时行情：持仓股 + 其板块 ETF
    codes = [p["code"] for p in pos]
    secs = {p["code"]: (ind.get(p["code"]) or p.get("sector") or "") for p in pos}
    etf_codes = [etf[s]["code"] for s in set(secs.values()) if s in etf and etf[s].get("code")]
    try:
        from datahub.realtime import fetch_quotes
        q, _ = fetch_quotes(sorted(set(codes + etf_codes)))
    except Exception as e:  # noqa: BLE001
        print(f"[14:45] 实时行情失败：{e}", file=sys.stderr)
        return 3
    def ma7(c):
        vals = [float((mkt.get(days[k]) or {}).get(c, {}).get("close") or np.nan) for k in range(i-7, i)]
        return float(np.nanmean(vals)) if np.isfinite(vals).sum() >= V7.MIN_MA_VALID else np.nan
    def vma5(c):
        vals = [float((mkt.get(days[k]) or {}).get(c, {}).get("amount") or np.nan) for k in range(i-5, i)]
        return float(np.nanmean(vals)) * 1000.0 if np.isfinite(vals).all() else np.nan  # 千元→元
    def sec_stats(s):
        e = etf.get(s)
        if not e or not e.get("code"):
            return None
        cl = e["close"]; am = e["amount"]; ds = e["dates"]
        prev = cl[-1]; m7 = float(np.mean(cl[-7:])); v5 = float(np.mean(am[-5:]))
        weak = 0
        for k in range(len(ds)-1, max(0, len(ds)-10), -1):
            prior = cl[max(0, k-7):k]
            if not prior: break
            if cl[k] < float(np.mean(prior)): weak += 1
            else: break
        return {"prev": prev, "ma7": m7, "vma5": v5, "weak": weak, "code": e["code"]}
    for p in pos:
        c = p["code"]; s = secs.get(c) or ""
        rec = {"code": c, "name": p.get("name") or c, "sector": s, "rules": [], "action": "hold"}
        qc = q.get(c) or {}
        px = float(qc.get("price") or 0); pct = float(qc.get("pct_chg") or 0)
        p7 = ma7(c); v5 = vma5(c)
        amt_proj = _amount_proj(float(qc.get("amount_wan") or 0), frac)
        if np.isfinite(p7) and px > 0 and px < p7:
            rec["rules"].append(f"个股破MA7（现价 {px:.2f} < MA7 {p7:.2f}）")
        if pct < 0 and np.isfinite(v5) and amt_proj > V7.EXIT_DUMP_VOL_MULT * v5:
            rec["rules"].append(f"个股放量下跌（预估额 {amt_proj/1e8:.2f} 亿 > {V7.EXIT_DUMP_VOL_MULT}×5日均）")
        if getattr(V7, "EXEC_STOP_LOSS", 0) > 0 and float(p.get("entry") or p.get("entry_px") or 0) > 0:
            ep = float(p.get("entry") or p.get("entry_px"))
            if px > 0 and (px / ep - 1) * 100 <= -float(V7.EXEC_STOP_LOSS):
                rec["rules"].append(f"灾难止损（浮亏 {(px/ep-1)*100:.2f}%）")
        st = sec_stats(s)
        if st:
            eq = q.get(st["code"]) or {}
            spx = float(eq.get("price") or 0); spct = float(eq.get("pct_chg") or 0)
            samp = _amount_proj(float(eq.get("amount_wan") or 0), frac)
            if st["weak"] >= V7.EXIT_SEC_WEAK_DAYS:
                rec["rules"].append(f"板块连弱（{st['weak']} 日不在 MA7 上）")
            if spct < 0 and np.isfinite(st["vma5"]) and st["vma5"] > 0 and samp > V7.EXIT_DUMP_VOL_MULT * st["vma5"]:
                rec["rules"].append(f"板块放量下跌（板块 {spct:+.2f}%）")
            if spct < V7.EXIT_SEC_DROP_PCT:
                rec["rules"].append(f"板块单日大跌（{spct:+.2f}% < {V7.EXIT_SEC_DROP_PCT}%）")
            rec["sector_pct"] = round(spct, 2)
        else:
            rec["rules"].append("（板块无 ETF，盘中不做板块判定）")
        rec["price"] = round(px, 2); rec["pct"] = round(pct, 2)
        if rec["rules"] and not any("无 ETF" in r for r in rec["rules"]):
            rec["action"] = "sell_1445"
            res["sells"].append(rec["code"])
        res["positions"].append(rec)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[14:45] 持仓 {len(res['positions'])} 只，触发 {len(res['sells'])} 只" + (f"：{res['sells']}" if res["sells"] else ""))
    if res["sells"] and not a.no_push:
        try:
            from quant.notify import load_config, send_report
            cfg = load_config()
            lines = [f"【14:45 盘中卖点】{today}"]
            for r in res["positions"]:
                if r["action"] == "sell_1445":
                    lines.append(f"- {r['name']}（{r['code']}）{'；'.join(r['rules'])}，现价 {r['price']}（{r['pct']:+.2f}%）→ 建议 14:45 卖出")
            lines.append("注：大盘卖点仍按收盘判定、次日开盘执行；20:00 会再给权威结论。")
            send_report(f"14:45 盘中卖点（{len(res['sells'])} 只）", chr(10).join(lines), cfg, today)
        except Exception as e:  # noqa: BLE001
            print(f"[14:45] 推送失败：{e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())