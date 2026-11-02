#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 `engine.pick` 的推荐结算进**独立台账**（与 playbook 台账分开）。

为什么需要它
------------
`settle_playbook.py` 按 `playbook_date` 结算，**不覆盖 pick 链路** ——
实测 `data/live/settlement.jsonl` 只有 9 条、`n_closed` 全为 0、`win_rate_pct` 全 null，
pick 的推荐**从未进过任何台账**，所以「实盘胜率」一直算不出来。

本脚本做三件事：
  1. 把 `data/live/pick_*.json` 的推荐（同日多次去重，保留最后一次）写进
     `data/live/pick_ledger.jsonl`，主键 `pick_date|ts_code`；
  2. 每天重算每条推荐的生命周期（未成交 / 持仓中 / 已平仓），**已平仓的冻结**不再改写；
  3. 输出统计：成交率、盯市浮盈、已平仓胜率。

口径（与已移除的取证脚本 `artifacts/live_verify.py` 对齐，且更贴近策略原意；该脚本
2026-11-02 清理移除，本节即定稿口径）
--------------------------------------------------
  · 买区：信号日 d 及之前的**官方**日线算 `compute_levels()` ⇒ T 日收盘定买区，盘中不变；
  · 挂单：d+1 挂 `buy_high` 限价单，`low <= buy_high` 视为成交，成交价 `min(open, buy_high)`；
  · 离场（**策略原生几何**，不再用「买区下沿」当止损）：
      止盈 `take_profit_1`（≈6×ATR）／止损 `stop_loss`（≈12×ATR 灾难刹车）／最长 `MAX_HOLD`
  · ⚠ `MAX_HOLD` 默认 **120**（策略原意）。持仓未满者标记 `open` 并记录盯市浮盈，
    因此**短期内平仓样本必然很少**，胜率要等自然累积 —— 这是正确行为，不是缺陷。

用法
----
    python scripts/settle_pick.py                 # 结算全部（增量、幂等）
    python scripts/settle_pick.py --report        # 只输出统计
    python scripts/settle_pick.py --quick-hold 20 # 附加「20 日快速口径」参考统计（不写台账）
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from collections import defaultdict
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import datahub.freeze as FZ  # noqa: E402
import datahub.rate_limit as rl  # noqa: E402
from quant.screen.levels import compute_levels  # noqa: E402

LIVE = os.path.join(ROOT, "data", "live")
LEDGER = os.path.join(LIVE, "pick_ledger.jsonl")
MAX_HOLD = 120          # 策略原意（与 levels.MAX_HOLD_DAYS 同源）
COST_PCT = 0.13


# ---------------------------------------------------------------- 读 pick
def load_picks(only_date: str | None = None) -> dict[tuple, dict]:
    """返回 {(as_of, code): rec}。

    ★★ 取样规则（2026-10-22 修正，此前取「同日最后一次」是错的）
    ---------------------------------------------------------
    `pick` 文件名里的日期是 **as_of（信号日）**，不是生成日；同一个 as_of 一天内可能被跑十几次。
    真正「你会照着下单」的是**次日盘前那次**，不是当天盘中的临时结果。
    实测反例：as_of=20261013 当天 14:41 盘中推荐了「风语筑」，
    但 10-14 09:11 盘前重算后只给 3 只、**风语筑已被剔除** ⇒ 盘中那份不该进台账。

    优先级（每票独立判定）：
      1. 生成日 > as_of 且 moment == preopen（次日盘前，最早的一次）
      2. 生成日 > as_of 且 moment == auction（次日集合竞价）
      3. 生成日 == as_of 且 moment in (closed, closing)（当晚定稿）
      4. 其余（盘中临时），最后兜底
    """
    cand: dict[str, list] = defaultdict(list)
    for f in sorted(glob.glob(os.path.join(LIVE, "pick_*.json"))):
        try:
            dj = json.load(open(f, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        as_of = dj.get("as_of")
        if not as_of:
            continue
        if only_date and as_of != only_date:
            continue
        gen = str(dj.get("generated_at") or "")
        mom = (dj.get("regime") or {}).get("moment") or ""
        cand[as_of].append((gen[:10], mom, gen, dj))

    def rank(item):
        """多份 pick JSON 的**取舍顺序**：生成于 as_of 之后的盘前 > 集合竞价 > 盘中 > 其它。

        ★ 同一 as_of 会存在多份 JSON（盘前/盘中/收盘各一版），必须明确取哪一份 ——
          取错会让「推荐时的行情口径」与「结算用的口径」错配。
        ★ 日期用字符串比较（`YYYY-MM-DD` vs `YYYYMMDD` 需先归一），故先拼 `asof_iso`。
        """
        gd, mom, gen, _dj = item
        # 生成日与 as_of 的关系需要日期比较，这里用字符串：YYYY-MM-DD vs YYYYMMDD
        asof_iso = f"{item[3]['as_of'][:4]}-{item[3]['as_of'][4:6]}-{item[3]['as_of'][6:]}"
        after = gd > asof_iso
        if after and mom == "preopen":
            return (0, gen)
        if after and mom == "auction":
            return (1, gen)
        if (not after) and mom in ("closed", "closing"):
            return (2, gen)
        if after:
            return (3, gen)
        return (4, gen)

    out: dict[tuple, dict] = {}
    for as_of, items in cand.items():
        items.sort(key=rank)
        _gd, mom, gen, dj = items[0]
        for r in dj.get("result", {}).get("buy_recommendations") or []:
            rec = dict(r)
            rec["_src_moment"] = mom
            rec["_src_generated_at"] = gen
            out[(as_of, r["ts_code"])] = rec
    return out


def load_ledger() -> dict[str, dict]:
    """读实盘台账 `data/live/pick_ledger.jsonl` → `{(pick_date|ts_code): row}`。

    ★ 单行损坏只跳过该行（不炸整轮）：台账是**唯一**的实盘检验证据，读不全好过读不了。
    ★ 主键缺失时用 `pick_date|ts_code` 兜底，保证旧格式行也能被识别。
    """
    if not os.path.exists(LEDGER):
        return {}
    rows = {}
    with open(LEDGER, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            try:
                r = json.loads(ln)
            except Exception:  # noqa: BLE001
                continue
            k = r.get("key") or f"{r.get('pick_date')}|{r.get('ts_code')}"
            rows[k] = r
    return rows


# ---------------------------------------------------------------- 行情
def fetch_daily(codes: list[str], start: str, end: str, pro) -> dict:
    """逐票取结算所需日线（按日期升序）；单票失败只打 stderr 并跳过。

    ★ 这里**故意逐票**而不是走 `daily_history` 批量：结算是低频、幂等、只跑几十只，
      且需要「接口刚出的最新一根」——批量层的缓存反而可能滞后。
    """
    daily = {}
    for i, c in enumerate(codes, 1):
        try:
            df = pro.daily(ts_code=c, start_date=start, end_date=end)
            if df is not None and len(df):
                daily[c] = df.sort_values("trade_date").to_dict("records")
        except Exception as e:  # noqa: BLE001
            print(f"  ! {c} {str(e)[:50]}", file=sys.stderr)
        if i % 25 == 0:
            print(f"  daily {i}/{len(codes)}", flush=True)
    return daily


# ---------------------------------------------------------------- 结算
def settle_one(key: str, pick_date: str, code: str, rec: dict,
               rows: list[dict], hold: int, prev: dict | None) -> dict:
    """算一条推荐的生命周期。已平仓且未请求重算 ⇒ 原样返回。"""
    if prev and prev.get("status") == "closed":
        return prev

    base = {
        "key": key, "pick_date": pick_date, "ts_code": code,
        "name": rec.get("name"), "theme": rec.get("theme"),
        "buy_low": None, "buy_high": None, "stop": None, "take": None,
        "status": "no_data", "fill_date": None, "fill_px": None,
        "exit_date": None, "exit_px": None, "reason": None,
        "days_held": 0, "ret": None, "mark_px": None, "mark_date": None,
        "mark_ret": None, "updated_at": datetime.now().isoformat(timespec="seconds"),
        "zone_signal_date": pick_date, "hold_rule": hold,
    }
    if not rows:
        return base

    idx = {r["trade_date"]: k for k, r in enumerate(rows)}
    if pick_date not in idx:
        base["status"] = "no_signal_bar"
        return base
    k0 = idx[pick_date]
    hist = rows[:k0 + 1]
    if len(hist) < 30:
        base["status"] = "insufficient_history"
        return base

    lv = compute_levels(hist)
    if not lv or not lv.buy_high:
        base["status"] = "no_zone"
        return base
    base.update(buy_low=lv.buy_low, buy_high=lv.buy_high,
                stop=lv.stop_loss, take=lv.take_profit_1,
                atr=round(lv.atr14, 4) if hasattr(lv, "atr14") else None)

    # ★★ 严格口径（与 engine.pick --strict-backtest-universe 一致）：
    #   若买区下沿高于信号日收盘 ⇒ 这是「次日溢价/打板」分支，回测从未采样；
    #   而且此时挂 buy_high 的限价单**次日开盘必然成交**（价格低于买区上沿），
    #   根本不是「回踩买入」⇒ 一并排除，否则会把追高单混进低吸统计。
    sig_close = hist[-1].get("close")
    if sig_close and lv.buy_low > sig_close:
        base["status"] = "excluded_pursuit"
        base["note"] = f"买区下沿 {lv.buy_low} > 信号日收盘 {sig_close}（打板/追高分支，回测未覆盖）"
        return base

    # 次日挂单
    if k0 + 1 >= len(rows):
        base["status"] = "pending_next_bar"
        return base
    nxt = rows[k0 + 1]
    if not (nxt["low"] <= lv.buy_high):
        base["status"] = "not_filled"
        base["mark_date"] = nxt["trade_date"]
        base["mark_px"] = nxt["close"]
        return base

    fill = min(nxt["open"], lv.buy_high)
    base.update(status="open", fill_date=nxt["trade_date"], fill_px=round(fill, 3))

    # 逐日检查离场
    last_idx = min(k0 + 1 + hold, len(rows) - 1)
    for j in range(k0 + 1, last_idx + 1):
        bar = rows[j]
        if j > k0 + 1:
            if bar["low"] <= lv.stop_loss:
                base.update(status="closed", exit_date=bar["trade_date"],
                            exit_px=round(lv.stop_loss, 3), reason="止损(灾难刹车)")
                break
            if bar["high"] >= lv.take_profit_1:
                base.update(status="closed", exit_date=bar["trade_date"],
                            exit_px=round(lv.take_profit_1, 3), reason="止盈")
                break
    if base["status"] != "closed" and last_idx > k0 + 1:
        # 到期：仅当持有已满 hold 天
        if last_idx - (k0 + 1) >= hold:
            bar = rows[last_idx]
            base.update(status="closed", exit_date=bar["trade_date"],
                        exit_px=round(bar["close"], 3), reason=f"到期({hold}日)")
        else:
            bar = rows[last_idx]
            base.update(mark_date=bar["trade_date"], mark_px=round(bar["close"], 3))

    # 计算持有天数与收益
    if base["fill_date"] and idx.get(base["fill_date"]) is not None:
        lastd = base["exit_date"] or base["mark_date"] or base["fill_date"]
        if idx.get(lastd) is not None:
            base["days_held"] = idx[lastd] - idx[base["fill_date"]]
    if base["fill_px"]:
        if base["exit_px"]:
            base["ret"] = round(base["exit_px"] / base["fill_px"] - 1, 5)
        elif base["mark_px"]:
            base["mark_ret"] = round(base["mark_px"] / base["fill_px"] - 1, 5)
    return base


# ---------------------------------------------------------------- 统计
def summarize(led: dict[str, dict], hold: int) -> dict:
    """按「持有上限」分组统计：信号数 / 成交率 / 已平仓 vs 持仓中 / 均值·中位·胜率·CI95·t。

    ★ `hold` 必须分组看：不同持有上限是**不同口径**，混在一起算均值没有意义。
    ★ 未平仓的用盯市收益（`mark_ret`）单列，不能混进已平仓的胜率。
    """
    rows = [r for r in led.values() if r.get("hold_rule") == hold]
    n = len(rows)
    filled = [r for r in rows if r["status"] in ("open", "closed")]
    closed = [r for r in rows if r["status"] == "closed" and r.get("ret") is not None]
    open_ = [r for r in rows if r["status"] == "open"]
    rets = [r["ret"] for r in closed]
    marks = [r["mark_ret"] for r in open_ if r.get("mark_ret") is not None]

    def st(xs):
        """一组收益率的统计块；空组返回 `{}`（不返回 0，避免被当成「胜率 0%」）。"""
        if not xs:
            return {}
        m = sum(xs) / len(xs)
        return {"n": len(xs), "mean_pct": round(m * 100, 2),
                "win_rate_pct": round(sum(1 for x in xs if x > 0) / len(xs) * 100, 1),
                "median_pct": round(sorted(xs)[len(xs) // 2] * 100, 2)}

    out = {
        "hold_rule": hold,
        "n_total": n,
        "n_filled": len(filled),
        "fill_rate_pct": round(len(filled) / max(1, n - len([r for r in rows if r["status"] == "excluded_pursuit"])) * 100, 1) if n else None,
        "n_not_filled": len([r for r in rows if r["status"] == "not_filled"]),
        "n_pending": len([r for r in rows if r["status"] in ("pending_next_bar", "no_data",
                                                             "no_signal_bar", "insufficient_history", "no_zone")]),
        "n_excluded_pursuit": len([r for r in rows if r["status"] == "excluded_pursuit"]),
        "n_closed": len(closed),
        "n_open": len(open_),
        "closed": st(rets),
        "mark": st(marks),
    }
    if len(rets) >= 3:
        m = sum(rets) / len(rets)
        sd = (sum((x - m) ** 2 for x in rets) / (len(rets) - 1)) ** 0.5
        se = sd / len(rets) ** 0.5
        out["closed"]["ci95_pct"] = [round((m - 1.96 * se) * 100, 2), round((m + 1.96 * se) * 100, 2)]
        out["closed"]["t_stat"] = round(m / se, 2) if se else None
    return out


def print_report(led: dict[str, dict], quick_hold: int | None):
    """打印台账统计（终端口径）。

    ★ `quick_hold` 那一段**明确标注「不是策略结论」**：它只是「强平 N 日」的参考口径，
      引用时必须带这个限定，否则会与策略原意的持有规则混为一谈。
    """
    print("\n=== pick 实盘台账统计 ===")
    print(f"台账条数: {len(led)}")
    for hold in sorted({r.get('hold_rule') for r in led.values() if r.get('hold_rule')}):
        s = summarize(led, hold)
        tag = "策略原意" if hold == MAX_HOLD else f"参考口径"
        print(f"\n持有上限 {hold} 日（{tag}）")
        print(f"  信号 {s['n_total']} · 成交 {s['n_filled']}（{s['fill_rate_pct']}%）"
              f" · 未成交 {s['n_not_filled']} · 待定 {s['n_pending']}"
              f" · 排除(追高分支) {s['n_excluded_pursuit']}")
        print(f"  已平仓 {s['n_closed']} · 持仓中 {s['n_open']}")
        if s["closed"]:
            c = s["closed"]
            print(f"  已平仓: 胜率 {c['win_rate_pct']}% 均值 {c['mean_pct']:+.2f}% "
                  f"中位 {c['median_pct']:+.2f}%"
                  + (f" CI95 [{c['ci95_pct'][0]:+.2f}, {c['ci95_pct'][1]:+.2f}] t={c['t_stat']}"
                     if c.get("ci95_pct") else ""))
        if s["mark"]:
            m = s["mark"]
            print(f"  持仓浮盈(盯市): {m['n']} 笔 均值 {m['mean_pct']:+.2f}% 胜率 {m['win_rate_pct']}%")
    if quick_hold:
        s = summarize(led, quick_hold)
        print(f"\n⚠ 参考口径（{quick_hold} 日强平，**不是策略结论**）："
              f"平仓 {s['n_closed']} 笔，均值 {s['closed'].get('mean_pct')}%"
              f"，胜率 {s['closed'].get('win_rate_pct')}%")


def main() -> int:
    """CLI：把历史推荐与真实行情结算进台账（**幂等**，可反复跑）。

    `--report` 只统计不写台账；`--quick-hold N` 额外给「强平 N 日」的参考口径。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="结算 engine.pick 的推荐（独立台账）")
    ap.add_argument("--date", default=None, help="只结某一天 YYYYMMDD")
    ap.add_argument("--end", default=None, help="行情截止日（默认今天）")
    ap.add_argument("--report", action="store_true", help="只输出统计，不写台账")
    ap.add_argument("--quick-hold", type=int, default=None,
                    help="附加 N 日强平的参考统计（不写台账）")
    args = ap.parse_args()

    led = load_ledger()
    if args.report:
        print_report(led, args.quick_hold)
        return 0

    picks = load_picks(args.date)
    if not picks:
        print("无 pick 可结算")
        print_report(led, args.quick_hold)
        return 0

    end = args.end or datetime.now().strftime("%Y%m%d")
    codes = sorted({c for (_d, c) in picks})
    print(f"[settle_pick] {len(picks)} 条推荐 / {len(codes)} 只标的 · 行情至 {end}", flush=True)
    pro = rl.get_pro()
    daily = fetch_daily(codes, "20260401", end, pro)

    rows_out = dict(led)
    changed = 0
    for (d, c), rec in picks.items():
        key = f"{d}|{c}"
        new = settle_one(key, d, c, rec, daily.get(c) or [], MAX_HOLD, led.get(key))
        if led.get(key) != new:
            changed += 1
        rows_out[key] = new

    # 按主键排序后写盘；**只有已平仓的才落冻结键**
    ordered = [rows_out[k] for k in sorted(rows_out)]
    facts = {}
    for r in ordered:
        if r.get("status") == "closed":
            facts[r["key"]] = {k: r.get(k) for k in
                               ("status", "exit_date", "exit_px", "reason", "ret", "fill_px", "fill_date")}
    path, info = FZ.frozen_write_jsonl_locked(
        LEDGER, ordered, key="key", facts=facts, label="pick_ledger")
    print(f"[settle_pick] 更新 {changed} 条 · 冻结 {len(facts)} 条已平仓 · → {path}", flush=True)
    print_report(rows_out, args.quick_hold)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
