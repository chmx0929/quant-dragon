#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 实盘结算闭环（P1-D，2026-10-01）—— 把「建议」变成「可检验的记录」。

为什么必须做（README P2-13 的原话）
----------------------------------
`reports/playbook_<date>.json` 已经是**结构化、可结算**的建议清单
（每只票都有 `buy_low / buy_high / stop_loss / take_profit_1`），
但系统**从不记录执行结果** ⇒ 等于放弃了**唯一的实盘检验机会**。
线上口径（`low_absorb` 七条 + ATR 离场）此前**从未被任何真实行情检验过**。

本脚本
------
读 T 日 playbook → 取每只票 T+1 起的真实行情 → **逐字复用回测的成交/离场规则**结算：

挂单（与 `backtest_plan_portfolio.simulate` 逐字一致）
  · 在 `buy_high` 挂限价买单，有效期 `ORDER_TTL=3` 个交易日
  · 成交价 = `min(开盘价, buy_high)`，且要求当日 `low ≤ buy_high`（触及买区才成交）
  · 一字涨停挂不进、成交额 < 5000 万不顺延、停牌顺延

离场（先触发先执行，T+1 起才可卖）
  ① 开盘 ≤ 止损 → 开盘价清仓    ② 开盘 ≥ 止盈 → 开盘价清仓
  ③ 盘中 ≤ 止损 → 止损价清仓    ④ 盘中 ≥ 止盈 → 止盈价清仓
  ⑤ 满 `MAX_HOLD_DAYS=120` 交易日 → 收盘价清仓（一字跌停顺延）

成本：`config.fees`（佣金 + 过户费 + 印花税 + 滑点），与回测**同一份实现**。

输出
----
`data/live/settlement.jsonl` —— **每个 playbook 日期一行**（重跑覆盖同一行，幂等）。
未到结算期（T+1 还没有行情）的票标记为 `pending`，不会被算进统计。

用法
----
    E:/anaconda3/python.exe scripts/settle_playbook.py --date 20260930
    E:/anaconda3/python.exe scripts/settle_playbook.py --all      # 结算全部历史 playbook
"""
from __future__ import annotations

import json
import math
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config.fees as F  # noqa: E402
from config.settings import REPORT_DIR  # noqa: E402
from datahub import freeze as FZ  # noqa: E402
from datahub.daily_history import load_one  # noqa: E402
from datahub.rate_limit import get_pro  # noqa: E402
from scripts import backtest_ab_tx as TX  # noqa: E402
from scripts.backtest_plan_portfolio import BUY_FEE, ORDER_TTL  # noqa: E402
from quant.screen.levels import MAX_HOLD_DAYS  # noqa: E402

LIVE_DIR = ROOT / "data" / "live"
SETTLE_FILE = LIVE_DIR / "settlement.jsonl"
SETTLE_NOTIONAL = 100_000.0  # 结算用固定名义本金（只算 % 收益，与用户真实本金无关）

# ★ 结算事实锁定（P0-1，2026-10-04）：只有这些字段算「已经发生的事实」。
#   刻意**不含** `status` —— `pending → open → closed` 是**正常推进**，必须放行；
#   也不含 `name / theme / buy_low / buy_high / ...`（那些是计划侧输入，不是结算结果）。
LOCKED_FIELDS = ("ts_code", "fill_date", "fill_px", "exit_date", "exit_px",
                 "reason", "days_held", "ret_pct", "gross_ret_pct", "win")


def _shares(fill: float, notional: float = SETTLE_NOTIONAL) -> int:
    """结算用整手股数：名义本金扣买入费用后能买的 100 股整数倍。

    ★ 用**固定名义本金**（10 万）而不是用户真实本金 —— 结算只报收益率（%），
      金额规模不影响统计，固定本金才能让历史各日可比。
    """
    return max(0, math.floor(notional / (fill * (1 + BUY_FEE)) / 100) * 100)


def simulate_trade(row: dict, days_after: list[str], bars: list[dict]) -> dict:
    """★ 纯函数（可离线测试）：给定计划与真实日线，重现成交/离场。

    days_after = playbook 日之后的交易日（升序）—— 用于挂单有效期计数（停牌也要占天数）
    bars       = 该票在 days_after 区间内的日线（升序，可能缺停牌日）
    """
    code = str(row.get("ts_code") or "")
    out = {"ts_code": code, "name": row.get("name"), "theme": row.get("theme"),
           "buy_low": row.get("buy_low"), "buy_high": row.get("buy_high"),
           "stop_loss": row.get("stop_loss"), "take_profit_1": row.get("take_profit_1"),
           "feasible": bool(row.get("feasible")), "status": "pending"}
    if not code or not days_after:
        return out
    if not bars:
        out["status"] = "no_data"
        return out
    bmap = {b["trade_date"]: b for b in bars}

    buy_high = float(row.get("buy_high") or 0)
    stop = float(row.get("stop_loss") or 0)
    tp = float(row.get("take_profit_1") or 0)
    if buy_high <= 0 or tp <= 0:
        out["status"] = "bad_plan"
        return out

    # ---- 挂单（有效期 ORDER_TTL 个交易日）----
    fill = None
    fill_i = None
    for i, d in enumerate(days_after[:ORDER_TTL]):
        b = bmap.get(d)
        if not b:
            continue  # 停牌顺延
        if (b.get("amount") or 0) < TX.MIN_AMOUNT:
            continue
        if TX._is_one_word(b) and (b.get("pct_chg") or 0) > 0:
            out.setdefault("rejects", []).append("one_word_limit_up")
            continue
        if b["low"] > buy_high:
            continue
        fill = min(b["open"], buy_high) if b["open"] > 0 else buy_high
        fill_i = i
        break
    if fill is None:
        out["status"] = "not_filled"
        return out
    out["fill_date"], out["fill_px"] = days_after[fill_i], round(fill, 3)

    # ---- 离场（T+1 起）----
    exit_px, reason, exit_i = None, "", None
    for j in range(fill_i + 1, len(days_after)):
        d = days_after[j]
        b = bmap.get(d)
        if not b:
            continue  # 停牌继续持有
        o, hh, ll, cl = b["open"], b["high"], b["low"], b["close"]
        if stop > 0 and o <= stop:
            exit_px, reason, exit_i = o, "stop_gap", j
        elif o >= tp:
            exit_px, reason, exit_i = o, "tp_gap", j
        elif stop > 0 and ll <= stop:
            exit_px, reason, exit_i = stop, "stop", j
        elif hh >= tp:
            exit_px, reason, exit_i = tp, "tp", j
        elif j - fill_i >= MAX_HOLD_DAYS:
            if TX._is_one_word(b) and (b.get("pct_chg") or 0) < 0:
                continue  # 一字跌停卖不掉 → 顺延
            exit_px, reason, exit_i = cl, "timeout_close", j
        if exit_px is not None:
            break

    if exit_px is None:
        out["status"] = "open"          # 仍在持有（未到期、未触发）
        out["days_held"] = len(days_after) - 1 - fill_i
        return out

    sh = _shares(fill)
    if sh <= 0:
        out["status"] = "too_small"
        return out
    cost = F.buy_cash(sh * fill, code)
    proceeds = F.sell_cash(sh * exit_px, code)
    out.update({
        "status": "closed", "exit_date": days_after[exit_i],
        "exit_px": round(exit_px, 3), "reason": reason,
        "days_held": exit_i - fill_i,
        "ret_pct": round((proceeds / cost - 1) * 100, 3),
        "gross_ret_pct": round((exit_px / fill - 1) * 100, 3),
        "win": proceeds > cost,
    })
    return out


def settle_row(row: dict, days_after: list[str], pro) -> dict:
    """联网版：取该票日线后调用 `simulate_trade`。"""
    code = str(row.get("ts_code") or "")
    if not code or not days_after:
        return simulate_trade(row, days_after, [])
    bars = load_one(pro, code, days_after[0], days_after[-1])
    return simulate_trade(row, days_after, bars)


def settle_one_date(date: str, pro, end: str | None = None) -> dict | None:
    """结算某一天计划书的全部订单；计划书不存在或没有订单时返回 None（不是空 dict）。

    ★ 结果经 `frozen_write_jsonl_locked` 按 `playbook_date` 分片锁定 ⇒
      已平仓事实不可被重跑改写（见 `LOCKED_FIELDS`）。
    """
    pj = REPORT_DIR / f"playbook_{date}.json"
    if not pj.exists():
        return None
    d = json.loads(pj.read_text(encoding="utf-8"))
    rows = [r for r in (d.get("orders", {}).get("rows") or [])]
    if not rows:
        return None
    end = end or datetime.now().strftime("%Y%m%d")
    cal = pro.trade_cal(exchange="SSE", start_date=date, end_date=end)
    all_days = sorted(str(x) for x in cal[cal["is_open"] == 1]["cal_date"])
    days_after = [x for x in all_days if x > date]

    details = [settle_row(r, days_after, pro) for r in rows]
    closed = [x for x in details if x["status"] == "closed"]
    openp = [x for x in details if x["status"] == "open"]
    pending = [x for x in details if x["status"] in ("pending", "no_data")]
    notfilled = [x for x in details if x["status"] == "not_filled"]
    rets = [x["ret_pct"] for x in closed]
    return {
        "playbook_date": date,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "data_end": end,
        "n_orders": len(rows),
        "n_feasible": sum(1 for r in rows if r.get("feasible")),
        "n_closed": len(closed), "n_open": len(openp),
        "n_pending": len(pending), "n_not_filled": len(notfilled),
        "fill_rate_pct": round(100.0 * (len(closed) + len(openp)) / len(rows), 1) if rows else 0.0,
        "win_rate_pct": round(100.0 * sum(1 for x in closed if x["win"]) / len(closed), 1) if closed else None,
        "mean_ret_pct": round(sum(rets) / len(rets), 2) if rets else None,
        # ★ 2026-11-14 修：原实现取 sorted[len//2]（偶数样本取**上中位数**），n=2 的
        #   [−5%, +3%] 会报 +3%，字段名却叫 median ⇒ 系统性偏乐观。改用真中位数。
        "median_ret_pct": round(statistics.median(rets), 2) if rets else None,
        "best": max(closed, key=lambda x: x["ret_pct"])["ts_code"] if closed else None,
        "worst": min(closed, key=lambda x: x["ret_pct"])["ts_code"] if closed else None,
        "details": details,
    }


def locked_facts(rec: dict) -> str | None:
    """★ 把一天记录里「已经发生的事实」投影成一个 sha1（P0-1 结算冻结）。

    只取 `status == "closed"` 的明细，且只取 `LOCKED_FIELDS` 这些**结果字段** ——
    成交价/日期、离场价/日期/原因、持有天数、收益率、胜负。
    按 `ts_code` 排序后再哈希，保证与明细顺序无关（排序必须确定性）。

    ★★ 返回 `None` 表示**这一天还没有任何已发生的事实**（全 pending / 未成交）——
    此时**绝不能**落一个「空集哈希」：等第一笔真正平仓时 facts 就会变化，
    被自己的锁定判成「冲突」⇒ **结算永远无法前进**（自锁死）。
    不落键 = 未锁定任何东西 = 首次平仓放行。
    """
    closed = [{k: x.get(k) for k in LOCKED_FIELDS}
              for x in (rec.get("details") or []) if x.get("status") == "closed"]
    if not closed:
        return None
    closed.sort(key=lambda d: str(d.get("ts_code")))
    return FZ.sha1_text(FZ.canonical(closed))


def _write(rec: dict, force: bool = False) -> tuple[str, dict]:
    """幂等写入 + **事实锁定**。

    同一 `playbook_date` 只保留最新一行（幂等）；
    但**已 closed 的结果写入后即封存** —— 后续重跑若改动它，拒绝写入并保留磁盘旧行。
    未成交 / 持有中 / 待结算这些**会随时间推进**的部分不受影响。
    """
    LIVE_DIR.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    bad: list[str] = []
    if SETTLE_FILE.exists():
        for ln in SETTLE_FILE.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            try:
                rows.append(json.loads(ln))
            except Exception:  # noqa: BLE001
                bad.append(ln)
    # ★ 2026-11-14 修 P1：原实现把解析失败的行直接 `continue` 丢掉，随后按 rows
    #   **整文件重写** ⇒ 该笔历史永久消失、指纹还被更新，事后无从发现。
    #   settlement.jsonl 是唯一不可重建的实盘证据 ⇒ 有坏行时拒绝重写（fail-closed）。
    if bad:
        print(f"[settle] ⚠ settlement.jsonl 有 {len(bad)} 行无法解析 ⇒ 拒绝整文件重写"
              f"（避免把历史一起静默抹掉）；请先备份、修好坏行再重跑。", file=sys.stderr)
        return FZ.STATUS_REFUSED, {"conflict_keys": [], "corrupt_lines": len(bad)}
    rows = [r for r in rows if r.get("playbook_date") != rec["playbook_date"]]
    rows.append(rec)
    rows.sort(key=lambda r: str(r.get("playbook_date") or ""))
    # ★ 只有「已经有平仓事实」的主键才落锁定；尚未平仓的**不落键**（见 locked_facts）
    fact = locked_facts(rec)
    facts = {rec["playbook_date"]: fact} if fact else {}
    return FZ.frozen_write_jsonl_locked(
        SETTLE_FILE, rows, key="playbook_date", facts=facts,
        label="settlement", force=force)


def main() -> int:
    """CLI：结算历史计划书（`--all` 全部 / `--date` 单日；`--end` 行情截止日）。

    ★ `--force-refreeze` 是**危险操作**：会改写已平仓的历史事实 ——
      而实盘盈亏是本项目唯一的不可重跑证据。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser(description="结算历史 playbook（建议 vs 真实行情）")
    ap.add_argument("--date", default=None, help="YYYYMMDD；不传且不给 --all 则结算最近一个")
    ap.add_argument("--all", action="store_true", help="结算 reports/ 下全部 playbook_*.json")
    ap.add_argument("--end", default=None, help="行情截止日（默认今天）")
    ap.add_argument("--force-refreeze", action="store_true",
                    help="★ 危险：允许改写**已锁定**（已平仓）的历史结算事实")
    args = ap.parse_args()

    dates = []
    # ★ 只认文件名形如 `playbook_<8位数字>.json` 的产物 —— 防止伴随文件
    #   （指纹 sidecar / 备份件）被当成计划书（派生物污染下游）。
    def _pb_date(p) -> str | None:
        """从文件名抽交易日：只接受 `playbook_<8位数字>.json`，其余一律 None。

        ★ 这是「派生物污染下游」的防线：指纹 sidecar / `.bak` 也会被
          `playbook_*.json` 通配命中，若不放行前先校验，会把它们当计划书去结算。
        """
        s = p.stem.replace("playbook_", "")
        return s if (len(s) == 8 and s.isdigit()) else None

    if args.all:
        dates = sorted(d for d in (_pb_date(p) for p in
                                   REPORT_DIR.glob("playbook_*.json")) if d)
    elif args.date:
        dates = [args.date]
    else:
        cand = sorted(p for p in REPORT_DIR.glob("playbook_*.json") if _pb_date(p))
        if not cand:
            print("[settle] reports/ 下没有 playbook_*.json", file=sys.stderr)
            return 1
        dates = [_pb_date(cand[-1])]

    pro = get_pro()
    done = 0
    for dt in dates:
        rec = settle_one_date(dt, pro, args.end)
        if rec is None:
            print(f"[settle] {dt}: 无 playbook 或 orders 为空，跳过", file=sys.stderr)
            continue
        st, det = _write(rec, force=args.force_refreeze)
        if st in FZ.REFUSED_STATUSES and det.get("corrupt_lines"):
            print(f"[settle] ⚠ {dt}: **未写入** —— 台账有 {det['corrupt_lines']} 行无法解析，"
                  f"拒绝整文件重写。请先备份 `data/live/settlement.jsonl` 并修复坏行。",
                  file=sys.stderr)
            continue
        if st in FZ.REFUSED_STATUSES:
            print(f"[settle] ⚠ {dt}: **未写入**（{st}）—— 已锁定的事实被改动："
                  f"{'、'.join(det.get('conflict_keys') or [])}\n"
                  f"         已平仓结果是**历史事实**，不该被重跑改写；"
                  f"确要覆盖请显式加 --force-refreeze。", file=sys.stderr)
            continue
        done += 1
        forced = "  ★ 已强制覆盖锁定事实" if det.get("conflict_keys") else ""
        print(f"[settle] {dt}: 建议 {rec['n_orders']} 只 / 已平仓 {rec['n_closed']} / "
              f"持有中 {rec['n_open']} / 未成交 {rec['n_not_filled']} / 待结算 {rec['n_pending']}"
              + (f" → 胜率 {rec['win_rate_pct']}% 均值 {rec['mean_ret_pct']}%"
                 if rec["n_closed"] else " → 尚无平仓样本")
              + f"  [{st}]{forced}")
    print(f"\n[settle] {done} 个日期已写入 {SETTLE_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
