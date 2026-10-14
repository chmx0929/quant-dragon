#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""挂单口径回测 —— 用「你真正会下的单」重算收益。

为什么必须单开一个回测
----------------------
此前所有回测的进出场口径是：

    T+1 **开盘价买入**（市价） → 固定持有 N 日 → **收盘价卖出**

而线上方案（`quant/screen/levels.py` + `engine/theme_pick.py`）让人做的是：

    在买区挂**限价买单** → 到**止盈价**减/清仓，到**止损价**无条件走

两者不是一回事，差别有三处，每一处都会改变收益：
  1. **进场**：市价买一定成交；限价买单**可能挂不到**（价格直接跑了）。
  2. **离场**：固定 N 日必卖 —— 线上没有这条规则，只有止盈/止损。
  3. **止盈**：旧回测从不主动止盈，浮盈回吐全部计入收益。

本脚本把口径改成线上那一套，因此它算出来的数字**才是照着下单能拿到的数字**。

口径定义（逐条明确，避免含糊）
------------------------------
- **候选**：题材启动日（该题材当日涨停 ≥ min_limit 家）里通过 `low_absorb` 七条硬门槛的
  **未涨停**个股。挂单口径对"涨停股溢价买点"不适用（那是突破单，不是限价单），
  故本轮回测**只覆盖低吸路径**。
- **进场**：T+1 起挂限价买单 @ `buy_high`（买区上沿，最易成交），有效期 `order_ttl` 日；
  当日 `low ≤ buy_high` 即成交，成交价 = `min(open, buy_high)`（跳空低开则按更优的开盘价）。
  一字涨停日不成交（挂不进）。
- **离场**：成交次日起（T+1 制度），逐日判定：
    ① 开盘 ≥ 止盈价 → 按开盘价成交（跳空高开）
    ② 开盘 ≤ 止损价 → 按开盘价成交（跳空低开）
    ③ 盘中 low ≤ 止损 → 按止损价成交（**同日双触时保守假设先止损**）
    ④ 盘中 high ≥ 止盈 → 按止盈价成交
  两段式：止盈1 卖一半，剩下一半继续持有到止盈2 / 止损。
- **兜底**：`max_hold` 个交易日内都没触发 → 按当日收盘价清仓（避免无限占用）。
- **成本**：买 0.175% / 卖 0.225%（与 `backtest_portfolio` 一致，含佣金+印花+滑点）。

★ 价位公式与线上**同源**：直接调用 `quant.screen.levels.compute_levels`，
  不复制一份阈值（复制=迟早漂移，正是审计陷阱 136）。
"""
from __future__ import annotations

import argparse
import bisect
import json
import statistics
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.backtest_ab_tx as TX  # noqa: E402
import scripts.backtest_portfolio as PF  # noqa: E402
from config.settings import DATA_DIR, resolve_trade_date  # noqa: E402
from quant.screen.levels import MAX_HOLD_DAYS, compute_levels  # noqa: E402

RESULT_DIR = DATA_DIR / "backtest"
RESULT_DIR.mkdir(parents=True, exist_ok=True)

BUY_FEE = 0.00175          # 0.175%（佣金 0.025% + 滑点 0.15%）
SELL_FEE = 0.00225         # 0.225%（佣金 + 印花 0.05% + 滑点）
ORDER_TTL = 3              # 限价买单有效期（交易日）
# ★ 兜底最长持有必须与线上同源（`quant/screen/levels.MAX_HOLD_DAYS` = 120）。
#   2026-10-14 修：此前写死 60 —— 待办 #13「回测兜底持有与线上同源」当时只改了
#   `backtest_plan_portfolio.py`、**漏了本脚本**，于是本脚本里自称「A 线上当前」的
#   基准一直用的是 60 日兜底（同源引用纪律被破坏，且没有任何断言看管）。
#   实测影响（窗口 20240102–20261009，同一批 41,609 笔成交，仅换 max_hold）：
#     max_hold=60  → 算术均值 +0.142% / 中位 +5.14% / 胜率 61.1% / 平均持仓 32.0 日
#     max_hold=120 → 算术均值 +0.332% / 中位 +6.25% / 胜率 64.8% / 平均持仓 42.7 日
#   ⇒ 影响**远大于** R7-7 按「咬合率 2.2%」给的估计（本策略平均持仓本来就长，
#     60 日上限咬得很紧）。取证脚本：`artifacts/r7_7_probe.py` / `.json`。
#   ⚠️ 连带后果：README §2.7 那张 2026-09-30 的表**在当前代码上已不可复现**
#     （该表 A 行写 −0.38% / 胜率 37.8% / 均持 9.5 日），需重跑全网格后重述（见 README §21.4）。
MAX_HOLD = MAX_HOLD_DAYS
WINDOW = 160               # 喂给 compute_levels 的日线窗口


# ============================================================ 历史序列（含 OHLC）
def build_hist_ohlc(mkt: dict, days: list[str], codes: set[str]) -> dict[str, dict]:
    """按票构建连续日线数组（只含实际有行情的交易日，与 levels._get_daily 口径一致）。"""
    hist: dict[str, dict] = {}
    for c in codes:
        idx, o, h, low, cl, amt, pc = [], [], [], [], [], [], []
        for di, d in enumerate(days):
            r = mkt.get(d, {}).get(c)
            if not r:
                continue
            idx.append(di)
            o.append(r.get("open") or 0.0)
            h.append(r.get("high") or 0.0)
            low.append(r.get("low") or 0.0)
            cl.append(r.get("close") or 0.0)
            amt.append(r.get("amount") or 0.0)
            pc.append(r.get("pct_chg") or 0.0)
        if len(idx) >= 30:
            hist[c] = {"idx": idx, "o": o, "h": h, "l": low, "c": cl,
                       "amt": amt, "pc": pc}
    return hist


def _rows_window(h: dict, p: int, n: int = WINDOW) -> list[dict]:
    """取到第 p 根为止的 n 根 K 线，供 compute_levels 使用（最后一根=信号日）。"""
    s = max(0, p - n + 1)
    # ★ pct_chg 必须传真实值：compute_levels 用它判定涨停股与止盈档位（5% 分档）
    return [{"open": h["o"][k], "high": h["h"][k], "low": h["l"][k],
             "close": h["c"][k], "pct_chg": h["pc"][k], "amount": h["amt"][k]}
            for k in range(s, p + 1)]


# ============================================================ 候选（只取低吸路径）
def prep_candidates(days: list[str], mkt: dict, lims: dict, th_members: dict,
                    hist: dict, min_limit: int = 3) -> list[dict]:
    """产出「信号 → 价位」清单（与配置无关，只算一次）。"""
    out: list[dict] = []
    skipped_no_plan = 0
    for i, d in enumerate(days):
        lim = lims.get(d) or set()
        if not lim:
            continue
        q = mkt[d]
        for th_name, mem in th_members.items():
            if len(lim & mem) < min_limit:
                continue
            for c in mem:
                if c in lim:                 # 低吸路径：当日必须未涨停
                    continue
                row = q.get(c)
                if not row:
                    continue
                h = hist.get(c)
                if not h:
                    continue
                p = bisect.bisect_left(h["idx"], i)
                if p >= len(h["idx"]) or h["idx"][p] != i:
                    continue
                # 线上七条硬门槛（复用 low_absorb 的实现，不复制阈值）
                why = TX.la_check(row["pct_chg"], (row.get("circ_mv") or 0) / 1e4,
                                  (row.get("amount") or 0) / 1e5, row["turnover_rate"],
                                  h["amt"], h["c"], p)
                if why:
                    continue
                lv = compute_levels(_rows_window(h, p))
                if lv is None or lv.is_limit_up or lv.buy_high <= 0 or lv.atr <= 0:
                    skipped_no_plan += 1
                    continue
                out.append({
                    "code": c, "theme": th_name, "day": i, "pos": p,
                    "buy_high": lv.buy_high, "buy_low": lv.buy_low,
                    "entry_mid": lv.entry_mid, "stop_struct": lv.stop_loss,
                    "atr": lv.atr, "last": lv.last, "rr_plan": lv.rr_ratio,
                })
    print(f"[of] 候选 {len(out)} 个（价位不可算跳过 {skipped_no_plan}）", file=sys.stderr)
    return out


# ============================================================ 单笔模拟
def sim_trade(cand: dict, h: dict, cfg: dict) -> dict:
    """模拟一笔「进场 + 止盈止损离场」。返回含离场原因与净收益的记录。

    cfg["entry_mode"]：
      "limit"  = 线上口径：买区上沿挂限价单，有效期 ORDER_TTL 日（**可能挂不到**）
      "market" = 旧回测口径：T+1 开盘市价买（对照组，用于隔离「进场方式」的影响）
    """
    idxarr = h["idx"]
    buy_high = cand["buy_high"]
    atr = cand["atr"]

    # ---------- 1) 进场 ----------
    fill_p = fill_p_pos = None
    if cfg.get("entry_mode", "limit") == "market":
        di = cand["day"] + 1
        p = bisect.bisect_left(idxarr, di)
        if p < len(idxarr) and idxarr[p] == di and h["o"][p] > 0:
            fill_p, fill_p_pos = h["o"][p], p          # 市价：开盘即成
            if h["amt"][p] < TX.MIN_AMOUNT:
                return {"filled": False, "reason": "illiquid"}
    for k in range(1, ORDER_TTL + 1) if fill_p is None else ():
        di = cand["day"] + k
        di = cand["day"] + k
        p = bisect.bisect_left(idxarr, di)
        if p >= len(idxarr) or idxarr[p] != di:
            continue                      # 停牌/无行情
        if h["amt"][p] < TX.MIN_AMOUNT:
            continue                      # 流动性不足
        o, hh, ll = h["o"][p], h["h"][p], h["l"][p]
        if o > 0 and abs(hh - o) / o <= 0.005 and abs(o - ll) / o <= 0.005 and o > buy_high:
            continue                      # 一字涨停，挂不进
        if ll > 0 and ll <= buy_high:
            fill_p = min(o, buy_high) if o > 0 else buy_high
            fill_p_pos = p
            break
    if fill_p is None or fill_p <= 0:
        return {"filled": False, "reason": "not_filled"}
    if cfg.get("entry_mode") == "open_on_fill":
        # ★ 逆向选择的控制实验：**同一批成交样本**、同一持有窗口，
        #   只把进场价从"限价成交价"换成"成交日开盘价"，差额即位进场价本身的影响。
        op = h["o"][fill_p_pos]
        if op > 0:
            fill_p = op

    # ---------- 2) 止盈/止损位 ----------
    entry = fill_p
    if cfg["stop_mode"] == "none":
        stop = 0.0                      # 0 = 不设止损（价格恒正，故 falsy 即关闭）
    elif cfg["stop_mode"] == "atr":
        stop = round(cand["entry_mid"] - cfg["stop_atr"] * atr, 2)
    else:
        stop = cand["stop_struct"]
    t1_mult = cfg["t1"]
    t2_mult = cfg["t2"]
    tp1 = round(cand["entry_mid"] + t1_mult * atr, 2)
    tp2 = round(cand["entry_mid"] + t2_mult * atr, 2)
    if tp2 <= tp1:
        tp2 = tp1
    # 极端情况：挂到的价格已经高于止盈 → 直接当日兑现（不装作没看见）
    tranches = [(0.5, tp1), (0.5, tp2)] if cfg["tp_mode"] == "tp12" else [(1.0, tp1)]

    notional = entry * (1 + BUY_FEE)
    proceeds = 0.0
    remaining = 1.0
    reasons: list[str] = []
    ambiguous = 0
    hold = 0
    p = fill_p_pos
    ti = 0
    while remaining > 1e-9 and hold < cfg["max_hold"]:
        p += 1
        hold += 1
        if p >= len(idxarr):
            break
        o, hh, ll = h["o"][p], h["h"][p], h["l"][p]
        if o <= 0:
            continue
        # --- 第一段：止损 ---
        if stop and ((o <= stop) or (ll <= stop)):
            px = o if o <= stop else stop
            if remaining > 1e-9 and stop and ll <= stop and hh >= (tranches[ti][1] if ti < len(tranches) else tp2):
                ambiguous += 1
            proceeds += remaining * px * (1 - SELL_FEE)
            reasons.append("stop_gap" if o <= stop else "stop")
            remaining = 0.0
            break
        # --- 第二段：逐档止盈 ---
        sold = False
        while ti < len(tranches) and remaining > 1e-9:
            frac, tp = tranches[ti]
            tag = "tp1" if ti == 0 else "tp2"
            if o >= tp:
                proceeds += frac * o * (1 - SELL_FEE)
                reasons.append(tag + "_gap")
                remaining -= frac
                ti += 1
                sold = True
            elif hh >= tp:
                proceeds += frac * tp * (1 - SELL_FEE)
                reasons.append(tag)
                remaining -= frac
                ti += 1
                sold = True
            else:
                break
        if not sold and ti >= len(tranches):
            break
    # --- 兜底：到期按收盘价清仓 ---
    forced = False
    if remaining > 1e-9:
        px = h["c"][min(p, len(idxarr) - 1)]
        if px and px > 0:
            proceeds += remaining * px * (1 - SELL_FEE)
            reasons.append("timeout_close")
            forced = True
            remaining = 0.0

    if remaining > 1e-9:
        return {"filled": True, "reason": "unclosed"}

    ret = proceeds / notional - 1
    return {"filled": True, "ret": ret, "entry": entry, "stop": stop,
            "tp1": tp1, "tp2": tp2, "hold": hold, "reasons": reasons,
            "ambiguous": ambiguous, "forced": forced,
            # 逆向选择度量：成交价相对信号日收盘的偏离（负=买在下跌里）
            "entry_vs_signal": (entry / cand["last"] - 1) if cand["last"] else 0.0,
            "end_reason": reasons[-1] if reasons else "?"}


# ============================================================ 统计
def _stat(xs: list[float]) -> dict:
    """xs 单位是 **百分比**。

    ★ 同时给出算术均值与几何均值：账户拿到的是几何均值，二者差 ≈ σ²/2，
      只看算术均值会系统性高估可实现的收益。
    """
    if not xs:
        return {"n": 0}
    s = sorted(xs)
    geo = 1.0
    for x in xs:
        geo *= (1 + x / 100.0)
    geo = (geo ** (1.0 / len(xs)) - 1) * 100 if geo > 0 else -100.0
    return {"n": len(xs), "mean": round(statistics.mean(xs), 3),
            "geo": round(geo, 3),
            "median": round(statistics.median(xs), 3),
            "win": round(100 * sum(1 for x in xs if x > 0) / len(xs), 1),
            "p10": round(s[int(len(s) * 0.10)], 2),
            "p25": round(s[int(len(s) * 0.25)], 2),
            "p75": round(s[int(len(s) * 0.75)], 2),
            "p90": round(s[int(len(s) * 0.90)], 2)}


def evaluate(cands: list[dict], hist: dict, cfg: dict) -> dict:
    """★ 所有收益一律换算成 **百分比** 输出（内部是小数，容易看错量级）。"""
    rets: list[float] = []
    holds: list[int] = []
    gaps: list[float] = []
    reasons = defaultdict(int)
    n_fill = n_amb = n_forced = 0
    for cd in cands:
        r = sim_trade(cd, hist[cd["code"]], cfg)
        if not r.get("filled"):
            reasons["not_filled"] += 1
            continue
        n_fill += 1
        if r.get("reason") == "unclosed":
            reasons["unclosed"] += 1
            continue
        rets.append(r["ret"] * 100.0)
        holds.append(r["hold"])
        gaps.append(r["entry_vs_signal"] * 100.0)
        n_amb += r["ambiguous"]
        n_forced += 1 if r["forced"] else 0
        for x in r["reasons"]:
            reasons[x] += 1
    n = len(cands)
    st = _stat(rets)
    if gaps:
        st["entry_gap"] = round(statistics.mean(gaps), 2)
    st.update({
        "fill_rate": round(100 * n_fill / n, 1) if n else 0.0,
        "stop_rate": round(100 * (reasons["stop"] + reasons["stop_gap"]) / n_fill, 1) if n_fill else 0.0,
        "tp_rate": round(100 * (reasons["tp1"] + reasons["tp2"]
                                + reasons["tp1_gap"] + reasons["tp2_gap"]) / n_fill, 1) if n_fill else 0.0,
        "timeout_rate": round(100 * reasons["timeout_close"] / n_fill, 1) if n_fill else 0.0,
        "avg_hold": round(statistics.mean(holds), 1) if holds else 0.0,
        "median_hold": round(statistics.median(holds), 1) if holds else 0.0,
        "ambiguous_days": n_amb,
    })
    return st


def default_cfgs() -> list[dict]:
    """★ 基准 = 线上当前口径；其余为对照。t1/t2 单位是 ATR 倍数。

    分组意图：
      A/B       = 线上现状（结构止损 ≈ 1×ATR，tp1=1.8ATR）
      C~G       = **只动止损宽度**，隔离「止损该设多宽」
      H/I       = 两段式止盈在宽止损下的表现
      [对照]    = 同一批成交样本换进场价 / 全样本市价进场，用于度量限价挂单的逆向选择
    """
    base = {"tp_mode": "tp1", "t1": 1.8, "t2": 3.5,
            "stop_mode": "struct", "stop_atr": 2.4, "max_hold": MAX_HOLD}
    out = [
        dict(base, label="A 线上当前(两段1.8/3.5, 结构止损)", tp_mode="tp12"),
        dict(base, label="B 全仓止盈@1.8 + 结构止损(≈1ATR)"),
        dict(base, label="C 全仓止盈@1.8 + 止损1.5ATR", stop_mode="atr", stop_atr=1.5),
        dict(base, label="D 全仓止盈@1.8 + 止损2.4ATR", stop_mode="atr", stop_atr=2.4),
        dict(base, label="E 全仓止盈@1.8 + 止损3.0ATR", stop_mode="atr", stop_atr=3.0),
        dict(base, label="F 全仓止盈@1.8 + 止损4.0ATR", stop_mode="atr", stop_atr=4.0),
        dict(base, label="G 全仓止盈@1.8 + 无止损", stop_mode="none"),
        dict(base, label="H 两段1.8/3.5 + 止损3.0ATR", tp_mode="tp12",
             stop_mode="atr", stop_atr=3.0),
        dict(base, label="I 两段1.8/3.5 + 无止损", tp_mode="tp12", stop_mode="none"),
        # ---- 控制实验：同一批成交样本，只改进场价 ----
        # ---- 有界暴露：宽止损 + 时间上限 ----
        dict(base, label="J 止盈@1.8 + 止损4ATR + 最长20日", stop_mode="atr",
             stop_atr=4.0, max_hold=20),
        dict(base, label="K 止盈@1.8 + 无止损 + 最长20日", stop_mode="none", max_hold=20),
        dict(base, label="L 止盈@1.8 + 无止损 + 最长40日", stop_mode="none", max_hold=40),
        dict(base, label="M 止盈@2.5 + 止损4ATR + 最长20日", t1=2.5, stop_mode="atr",
             stop_atr=4.0, max_hold=20),
        dict(base, label="N 两段1.8/3.5 + 止损4ATR + 最长40日", tp_mode="tp12",
             stop_mode="atr", stop_atr=4.0, max_hold=40),
        # ---- 控制实验：同一批成交样本，只改进场价 ----
        dict(base, label="[对照] 同批样本·成交日开盘价进场", stop_mode="none",
             entry_mode="open_on_fill"),
        dict(base, label="[对照] 全样本·T+1开盘市价进场", stop_mode="none",
             entry_mode="market"),
    ]
    return out


def run(start: str = "20240101", end: str | None = None, min_limit: int = 3,
        max_themes: int = 40, cfgs: list[dict] | None = None) -> dict:
    # ★ end 默认 None ⇒ 取最近已完成交易日（纪律 13）；不再静默沿用固定历史日。
    end, _src = resolve_trade_date(end)
    pro = TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = TX.load_market(pro, days)
    lims = TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    print(f"[of] 有效交易日 {len(days)} 天", file=sys.stderr)
    th_members = PF.load_themes_cached(pro, max_themes)   # 命中磁盘缓存，不打接口
    all_codes = set().union(*th_members.values()) if th_members else set()
    print(f"[of] 板块 {len(th_members)} 个 / 成分股 {len(all_codes)} 只", file=sys.stderr)
    hist = build_hist_ohlc(mkt, days, all_codes)
    cands = prep_candidates(days, mkt, lims, th_members, hist, min_limit)

    cfgs = cfgs or default_cfgs()
    results = []
    for cfg in cfgs:
        st = evaluate(cands, hist, cfg)
        st["label"] = cfg["label"]
        st["cfg"] = {k: v for k, v in cfg.items() if k != "label"}
        results.append(st)
        print("[of] %-30s n=%-6s 成交%5.1f%% 均值%+7.2f%% 中位%+7.2f%% 胜率%5.1f%% "
              "均持%4.1f日 成交价vs信号日收盘%+5.2f%%"
              % (cfg["label"], st.get("n", 0), st.get("fill_rate", 0), st.get("mean", 0),
                 st.get("median", 0), st.get("win", 0), st.get("avg_hold", 0),
                 st.get("entry_gap", 0)), file=sys.stderr)

    return {"window": {"start": start, "end": end, "min_limit": min_limit,
                       "themes": len(th_members), "order_ttl": ORDER_TTL,
                       "candidates": len(cands)},
            "results": results,
            "generated_at": datetime.now().isoformat(timespec="seconds")}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20240101")
    ap.add_argument("--end", default=None,
                    help="YYYYMMDD；不传则取最近已完成交易日")
    ap.add_argument("--min-limit", type=int, default=3)
    ap.add_argument("--themes", type=int, default=40)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    # ★ 不再硬编码默认日期（纪律 13）；resolve_trade_date 返回元组，必须解包。
    args.end, _src = resolve_trade_date(args.end)
    r = run(args.start, args.end, args.min_limit, args.themes)
    p = Path(args.out) if args.out else RESULT_DIR / f"orderflow_{args.start}_{args.end}.json"
    p.write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(r, ensure_ascii=False, indent=2))
    print(f"\n[orderflow] → {p}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
