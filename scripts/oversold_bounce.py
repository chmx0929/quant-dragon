#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""超跌反弹信号（独立策略，T+1 卖出）—— 与「题材低吸」完全分离。

信号（T 日收盘可判定）
----------------------
  prev5_cum < -15%          前 5 个交易日（含 T）累计跌幅
  day_pct ∈ (-9%, -7%]      当日跌幅（金溢科技 10-15 是 -7.10%）
  T 日非一字跌停            否则买不进

卖出：**T+1 收盘卖**。
  依据（668 天回测，分年）：T+1 **收盘**卖 2024 +1.79% / 2025 +0.70% / 2026 +0.67%，
  三年全正且波动最小；而 T+5 在 2026 仅 +0.12%、更严门槛的方案 B 在 2026 转负。
  ⇒ T+1 收盘是唯一在弱市仍为正的卖法。

⚠ 定位与边界
------------
  · **不并入 `engine.pick`**：那条链是「题材确认 + 回踩买区 + 6×ATR 止盈 + 120 日持有」，
    与本策略（全市场扫描 + 当日尾盘买 + 次日开盘卖）是两套几何，混在一起会互相污染回测结论。
  · 本模块只产出**候选清单**与**独立台账**，不参与现有报告的买卖建议。
  · 2026 年实测期望约 +1.08%/笔（毛），扣双边费用后 ≈ +0.9%；样本 2,572 / 全年。

用法
----
    python scripts/oversold_bounce.py --scan            # 扫描今日信号
    python scripts/oversold_bounce.py --scan 20261022   # 扫描指定日
    python scripts/oversold_bounce.py --settle          # 结算未平仓记录（T+1 开盘卖）
    python scripts/oversold_bounce.py --report          # 看台账统计
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import datahub.freeze as FZ  # noqa: E402
import datahub.rate_limit as rl  # noqa: E402

LEDGER = os.path.join(ROOT, "data", "live", "oversold_ledger.jsonl")
PREV5_MAX = -15.0
DAY_LO, DAY_HI = -9.0, -7.0


def _market_day(pro, date: str) -> dict:
    """某日全市场日线：{code: {open,high,low,close,pre_close,pct_chg,amount}}"""
    df = pro.daily(trade_date=date)
    if df is None or len(df) == 0:
        return {}
    return {r["ts_code"]: r for r in df.to_dict("records")}


def _prev_days(pro, date: str, n: int = 5) -> list[str]:
    """取 `date` 及之前 n 个交易日（升序）。

    ★ 窗口起点按 `date` 回推，**不硬编码年份**（原实现写死 `20260901`：
      历史回跑到 2026-08 会取到空窗口，纯属隐性限制）。5 个交易日 ≈ 7 个日历日，
      留 30 天余量覆盖国庆/春节长假。
    """
    d0 = datetime.strptime(date, "%Y%m%d")
    start = (d0 - timedelta(days=30)).strftime("%Y%m%d")
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=date,
                        is_open="1", fields="cal_date")
    ds = sorted(cal["cal_date"].tolist())
    ds = [d for d in ds if d <= date]
    return ds[-n:]


def scan(date: str | None = None) -> list[dict]:
    """扫 `date` 的超跌反弹信号；`date` 缺省取今天。

    ★ 实际扫描日 = 「≤ date 的最近一个交易日」（`days[-1]`），**不是** `date` 本身：
      周末 / 节假日 / 凌晨未开盘时 `date` 不是交易日，`maps` 里没有这一天
      ⇒ 原实现直接 `maps[date]` 会 KeyError（2026-10-24 周六 00:05 实测：
      `KeyError: '20261024'`）。台账里的 `date` 也必须记实际扫描日，
      否则 `settle()` 永远查不到那天的行情、记录会一直 pending。
    """
    pro = rl.get_pro()
    date = date or datetime.now().strftime("%Y%m%d")
    days = _prev_days(pro, date, 5)
    if len(days) < 5:
        print(f"[scan] 交易日不足：{days}", file=sys.stderr)
        return []
    eff = days[-1]
    if eff != date:
        print(f"[scan] {date} 不是交易日 ⇒ 按最近已完成交易日 {eff} 扫描",
              file=sys.stderr)
    print(f"[scan] {eff}，前 5 日 {days[0]}~{days[-1]}", flush=True)

    maps = {d: _market_day(pro, d) for d in days}
    today = maps[eff]
    if not today:
        # ★ 「当日行情没发布」≠「今天没有信号」。官方 `daily` 通常 17~20 点才齐，
        #   收盘后立刻跑（16:35）会拿到空表 —— 返回 [] 会被读成「今天没有超跌反弹机会」，
        #   属于把缺数据说成结论。必须显式失败。
        raise RuntimeError(
            f"{eff} 全市场日线为空（官方数据可能尚未发布）⇒ 拒绝产出「无信号」结论")
    print(f"[scan] 全市场 {len(today):,} 只", flush=True)

    # 行业映射（用于标注，不参与筛选）
    ind = {}
    try:
        db = pro.stock_basic(exchange="", list_status="L", fields="ts_code,name,industry")
        for r in db.to_dict("records"):
            ind[r["ts_code"]] = (r.get("name"), r.get("industry"))
    except Exception as e:  # noqa: BLE001
        print(f"[scan] ⚠ 行业映射获取失败（仅影响标注，不影响筛选）：{str(e)[:60]}",
              file=sys.stderr)

    hits = []
    for c, b in today.items():
        p = b.get("pct_chg")
        if p is None or not (DAY_LO < p <= DAY_HI):
            continue
        cum, ok = 0.0, True
        for d in days:
            bb = maps[d].get(c)
            if not bb or bb.get("pct_chg") is None:
                ok = False
                break
            cum += bb["pct_chg"]
        if not ok or cum >= PREV5_MAX:
            continue
        if b.get("high") == b.get("low") and p <= -9.8:      # 一字跌停买不进
            continue
        name, industry = ind.get(c, (None, None))
        hits.append(dict(date=eff, ts_code=c, name=name, industry=industry,
                         close=round(b["close"], 2), day_pct=round(p, 2),
                         prev5_cum=round(cum, 2), amount_yi=round((b.get("amount") or 0) / 1e5, 2),
                         status="open", fill_date=None, fill_px=None,
                         exit_date=None, exit_px=None, ret=None,
                         rule="prev5<-15 & day(-9,-7] & T+1收盘卖"))
    hits.sort(key=lambda r: r["prev5_cum"])
    return hits


def settle() -> int:
    """T+1 开盘卖出结算。"""
    if not os.path.exists(LEDGER):
        print("台账不存在，先 --scan")
        return 0
    rows = [json.loads(l) for l in open(LEDGER, encoding="utf-8") if l.strip()]
    pro = rl.get_pro()
    n_new = 0
    for r in rows:
        if r.get("status") == "closed":
            continue
        try:
            # 该股信号日之后的第一个交易日
            cal = pro.trade_cal(exchange="SSE", start_date=r["date"],
                                end_date=datetime.now().strftime("%Y%m%d"),
                                is_open="1", fields="cal_date")
            ds = sorted(x for x in cal["cal_date"].tolist() if x > r["date"])
            if not ds:
                r["status"] = "pending"
                continue
            nxt = ds[0]
            df = pro.daily(ts_code=r["ts_code"], trade_date=nxt)
            if df is None or len(df) == 0:
                r["status"] = "pending"
                continue
            row = df.iloc[0]
            r["fill_date"] = nxt
            r["fill_px"] = round(min(r["close"], row["open"]), 3)
            r["exit_date"] = nxt
            # ★ T+1 **收盘**卖（不是开盘）：
            #   实测 T+1 开盘 +0.33% vs T+1 收盘 +1.12%；三年分年 T+1 收盘最稳
            #   （2024 +1.79% / 2025 +0.70% / 2026 +0.67%）。
            r["exit_px"] = round(row["close"], 3)
            r["ret"] = round(r["exit_px"] / r["close"] - 1, 5)
            r["status"] = "closed"
            n_new += 1
        except Exception as e:  # noqa: BLE001
            print(f"  ! {r['ts_code']} {str(e)[:40]}", file=sys.stderr)
            r["status"] = "error"

    ordered = sorted(rows, key=lambda r: (r["date"], r["ts_code"]))
    facts = {f"{r['date']}|{r['ts_code']}": {k: r.get(k) for k in
                                             ("status", "exit_date", "exit_px", "ret")}
             for r in ordered if r.get("status") == "closed"}
    path, _info = FZ.frozen_write_jsonl_locked(
        LEDGER, ordered, key=("date", "ts_code"), facts=facts, label="oversold_ledger")
    print(f"[settle] 新增平仓 {n_new} 条 → {path}")
    return n_new


def scan_and_write(date: str | None = None) -> list[dict]:
    hits = scan(date)
    if not hits:
        print("[scan] 今日无符合信号的标的")
        return []
    rows = []
    if os.path.exists(LEDGER):
        rows = [json.loads(l) for l in open(LEDGER, encoding="utf-8") if l.strip()]
    have = {f"{r['date']}|{r['ts_code']}" for r in rows}
    added = 0
    for h in hits:
        k = f"{h['date']}|{h['ts_code']}"
        if k not in have:
            rows.append(h)
            added += 1
    ordered = sorted(rows, key=lambda r: (r["date"], r["ts_code"]))
    facts = {f"{r['date']}|{r['ts_code']}": {kk: r.get(kk) for kk in
                                             ("status", "exit_date", "exit_px", "ret")}
             for r in ordered if r.get("status") == "closed"}
    # ★ 主键必须是 **复合键 (date, ts_code)**：同一天会命中多只票，单字段 `key="date"`
    #   拼出的键（"20261023"）与 `facts` 的键（"20261023|000668.SZ"）对不上 ⇒
    #   freeze 的 fail-closed 自检抛 ValueError，**整张台账写不进去**。
    #   2026-10-23 只修了 settle()，漏了这里（2026-10-24 实测：scan 仍报错）。
    FZ.frozen_write_jsonl_locked(LEDGER, ordered, key=("date", "ts_code"),
                                 facts=facts, label="oversold_ledger")
    print(f"\n[scan] 命中 {len(hits)} 只，新增入库 {added} 条")
    print(f"{'代码':<12}{'名称':<8}{'收盘':>8}{'当日':>8}{'前5日':>9}{'行业'}")
    for h in hits[:25]:
        print(f"{h['ts_code']:<12}{(h['name'] or '')[:6]:<8}{h['close']:>8.2f}"
              f"{h['day_pct']:>7.2f}%{h['prev5_cum']:>8.2f}%  {h['industry'] or ''}")
    if len(hits) > 25:
        print(f"  ... 共 {len(hits)} 只")
    return hits


def report():
    if not os.path.exists(LEDGER):
        print("台账不存在")
        return
    rows = [json.loads(l) for l in open(LEDGER, encoding="utf-8") if l.strip()]
    closed = [r for r in rows if r.get("status") == "closed" and r.get("ret") is not None]
    print(f"\n=== 超跌反弹台账（T+1 收盘卖）===")
    print(f"总记录 {len(rows)} · 已平仓 {len(closed)} · 待结算 {len(rows)-len(closed)}")
    if closed:
        xs = [r["ret"] for r in closed]
        m = sum(xs) / len(xs)
        win = sum(1 for x in xs if x > 0) / len(xs) * 100
        print(f"胜率 {win:.1f}% · 均值 {m*100:+.2f}% · 中位 {sorted(xs)[len(xs)//2]*100:+.2f}%")
        if len(xs) >= 3:
            sd = (sum((x - m) ** 2 for x in xs) / (len(xs) - 1)) ** 0.5
            se = sd / len(xs) ** 0.5
            print(f"CI95 [{(m-1.96*se)*100:+.2f}%, {(m+1.96*se)*100:+.2f}%] t={m/se:.2f}")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="超跌反弹信号（独立策略，T+1 卖出）")
    ap.add_argument("--scan", nargs="?", const="__today__", default=None,
                    help="扫描信号（可指定 YYYYMMDD，默认今天）")
    ap.add_argument("--settle", action="store_true", help="结算未平仓记录")
    ap.add_argument("--report", action="store_true", help="看统计")
    args = ap.parse_args()

    if args.settle:
        settle()
        report()
    elif args.scan:
        d = None if args.scan == "__today__" else args.scan
        try:
            scan_and_write(d)
        except RuntimeError as e:
            # 数据未就绪：明确失败（让上游心跳记 fail），不冒充「无信号」。
            print(f"[scan] ✗ {e}", file=sys.stderr)
            return 4
    elif args.report:
        report()
    else:
        ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
