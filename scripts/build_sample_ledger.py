#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 实盘样本台账 + 偏差追踪（A-1，2026-10-11）—— 把结算事实变成**看得见**的东西。

为什么需要（先说清楚它**不是**什么）
------------------------------------
「实盘样本台账」这件事**本体已经存在**：`scripts/settle_playbook.py` 早已把
「建议 → 真实行情结算」闭环做完，逐字复用回测的成交/离场规则，写入
`data/live/settlement.jsonl`（`details[].reason` 连 `tp_gap / stop_gap` 都记了），
并有 `frozen_write_jsonl_locked` 的**事实锁定**保护。**不需要再造一个台账。**

真正的缺口只有三个，本脚本只补这三个：

  ① **没有视图** —— `settlement.jsonl` 是机读 JSONL，看不出「谁在持有 / 持有多久」。
  ② **没有偏差对照** —— 实盘样本与回测预期**从来没有并排放过**，
     于是「实盘是否与回测同向」这个问题无法回答（这正是冻结期要等的东西）。
  ③ **持有中的仓位看不到浮盈**，也没有「接飞刀」标记（纪律 44 的核心变量）。

★ 本脚本**只读聚合**，不写任何策略产物、不改任何策略参数（纪律 31 策略冻结期）。
★ 所有数字**现算**（纪律 22）：取不到就写 `null`，报告侧显示「—」，**绝不回退旧值**。

本脚本**已抓到的第一个真实缺陷**（这就是它存在的理由）
------------------------------------------------------
`settlement.jsonl` 里 `playbook_date=20261008` 那条记录，**全部 2 只都是 `no_data`** ——
因为它在 2026-10-09 09:04 结算，而**当日日线尚未发布**。它和一条正常记录长得一模一样，
机读 JSONL 里完全看不出来。重跑 `settle_playbook.py --all` 后恢复正常（1 持有 / 1 未成交）。
⇒ 本脚本的 `health` 块专门盯这一类「结算口径落后于行情」的静默降级。

输入 / 输出
-----------
  data/live/settlement.jsonl        ← 结算事实（settle_playbook.py 产出）
  data/backtest/plangeom_*.json     ← 回测预期基线（定稿口径：per_theme=1 / max_pos=20）
  data/live/sample_ledger.json      → 机器可读台账（本脚本产出，**不在冻结名单内**）
  stdout                            → 人类可读台账

用法
----
    E:/anaconda3/python.exe scripts/build_sample_ledger.py
    E:/anaconda3/python.exe scripts/build_sample_ledger.py --no-quote   # 离线（跳过取价）
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR, resolve_trade_date  # noqa: E402
from quant.screen.levels import MAX_HOLD_DAYS  # noqa: E402
# ★ 样本进度同源引用（纪律 11）：绝不在本脚本里另写一个阈值或计数口径 ——
#   进度与判定全部取自 `scripts.daily_guard.sample_progress()`。
from scripts.daily_guard import sample_progress  # noqa: E402

LIVE_DIR = DATA_DIR / "live"
SETTLE_FILE = LIVE_DIR / "settlement.jsonl"
LEDGER_FILE = LIVE_DIR / "sample_ledger.json"
BT_DIR = DATA_DIR / "backtest"

SCHEMA = 1

#: 离场原因的中文名（与 `simulate` 的 reason 字面量一一对应）。
REASON_CN = {
    "tp": "盘中触止盈",
    "tp_gap": "跳空达止盈",
    "stop": "盘中触止损",
    "stop_gap": "跳空破止损",
    "timeout_close": "到期平仓",
}
REASON_ORDER = ("tp", "tp_gap", "stop", "stop_gap", "timeout_close")


# ─────────────────────────── 输入读取 ───────────────────────────

def load_settlement(path: Path = SETTLE_FILE) -> list[dict]:
    """读结算 JSONL。坏行**显式跳过并计数**（兜底不得只 `pass`，纪律 35③）。"""
    if not path.exists():
        return []
    out: list[dict] = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        try:
            out.append(json.loads(ln))
        except json.JSONDecodeError as e:
            print(f"[ledger] ⚠ 跳过无法解析的结算行：{e}", file=sys.stderr)
    out.sort(key=lambda r: str(r.get("playbook_date") or ""))
    return out


def load_baseline(bt_dir: Path = BT_DIR) -> dict | None:
    """取「定稿口径」回测预期基线。

    ★ 判据必须**同时**满足（缺一不可，否则会静默选到别的实验）：
        · `sweep_target.max_pos == 20`
        · `sweep_target.per_theme == 1`（每题材 1 只 —— 定稿池，纪律 24）
        · **不含 `plan_per_theme`**（该键非空表示「plan 池本身被放大」，
          是另一个实验，例如 `plangeom_pt3_*.json` 的 `plan_per_theme=3`）。
      ⚠️ 实测教训：只判 `per_theme==1` 会选中 `plangeom_pt3_*`（n=636 / 中位 +5.15%），
      与定稿（n=611 / 中位 +4.95%）**不是同一口径** —— 这正是纪律 10 说的
      「命中必须比对指纹，不能只看文件存在」。
    ★ 文件选择**不用 `st_mtime`**（纪律 22）：按 (窗口末日, 文件名) 确定性排序取最后一份。
    ★ 取不到 → 返回 `None`，报告侧如实显示「基线不可用」，**不编数字**。
    """
    cands: list[tuple[str, str, dict, dict]] = []
    rejected: list[str] = []
    for p in sorted(bt_dir.glob("plangeom_*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as e:
            print(f"[ledger] ⚠ 跳过无法解析的基线候选 {p.name}：{e}", file=sys.stderr)
            continue
        w = d.get("window") or {}
        tgt = w.get("sweep_target") or {}
        ok = (tgt.get("per_theme") == 1 and tgt.get("max_pos") == 20
              and tgt.get("plan_per_theme") in (None, 1))
        if not ok or not (d.get("results") or []):
            rejected.append(p.name)
            continue
        cands.append((str(w.get("end") or ""), p.name, d, d["results"][0]))
    if not cands:
        return None
    cands.sort(key=lambda t: (t[0], t[1]))
    end, name, doc, r = cands[-1]
    w = doc.get("window") or {}
    tgt = w.get("sweep_target") or {}
    br = dict(r.get("by_reason") or {})
    tot = sum(br.values()) or 0
    return {
        "source_file": name,
        "candidates_accepted": [c[1] for c in cands],
        "candidates_rejected": rejected,
        "selection_rule": "per_theme==1 ∧ max_pos==20 ∧ 无 plan_per_theme（定稿池）",
        "window": {"start": w.get("start"), "end": w.get("end"), "days": w.get("days")},
        "max_pos": tgt.get("max_pos"),
        "per_theme": tgt.get("per_theme"),
        "regimes": tgt.get("regimes"),
        "n_trades": r.get("n_trades"),
        "win_pct": r.get("trade_win_pct"),
        "mean_pct": r.get("trade_mean_pct"),
        "median_pct": r.get("trade_median_pct"),
        "geo_pct": r.get("trade_geo_pct"),
        "hold_mean_days": r.get("hold_mean_days"),
        "by_reason": br,
        "reason_share_pct": {k: (round(100.0 * v / tot, 1) if tot else None)
                             for k, v in br.items()},
    }


# ─────────────────────────── 聚合 ───────────────────────────

def _funnel(records: list[dict], by_status: Counter) -> dict:
    """推荐 → 可下单 → 成交 → 平仓 的全链路漏斗。"""
    n_orders = sum(int(r.get("n_orders") or 0) for r in records)
    n_feasible = sum(int(r.get("n_feasible") or 0) for r in records)
    n_filled = by_status.get("open", 0) + by_status.get("closed", 0)
    n_closed = by_status.get("closed", 0)
    def _pct(a, b):
        return round(100.0 * a / b, 1) if b else None
    return {
        "n_recommended": n_orders,
        "n_feasible": n_feasible,
        "n_filled": n_filled,
        "n_closed": n_closed,
        "feasible_share_pct": _pct(n_feasible, n_orders),
        "fill_share_pct": _pct(n_filled, n_orders),
        "close_share_pct": _pct(n_closed, n_filled),
    }


def _live_stats(details: list[dict]) -> dict:
    closed = [d for d in details if d.get("status") == "closed"]
    rets = sorted(float(d["ret_pct"]) for d in closed if d.get("ret_pct") is not None)
    wins = [d for d in closed if d.get("win")]
    holds = [float(d["days_held"]) for d in closed if d.get("days_held") is not None]
    reasons = Counter(str(d.get("reason")) for d in closed if d.get("reason"))
    tot = sum(reasons.values()) or 0
    med = None
    if rets:
        n = len(rets)
        med = rets[n // 2] if n % 2 else round((rets[n // 2 - 1] + rets[n // 2]) / 2, 3)
    return {
        "n_closed": len(closed),
        "win_pct": round(100.0 * len(wins) / len(closed), 1) if closed else None,
        "mean_pct": round(sum(rets) / len(rets), 3) if rets else None,
        "median_pct": med,
        "hold_mean_days": round(sum(holds) / len(holds), 1) if holds else None,
        "by_reason": dict(reasons),
        "reason_share_pct": {k: (round(100.0 * v / tot, 1) if tot else None)
                             for k, v in reasons.items()},
    }


def _deviation(live: dict, baseline: dict | None) -> dict:
    """实盘 vs 回测预期。**样本不足时一律 `null`**（纪律 22，绝不拿旧数字充数）。"""
    if baseline is None:
        return {"available": False, "reason": "回测基线不可用"}
    if not live["n_closed"]:
        return {"available": False,
                "reason": f"实盘已平仓样本 {live['n_closed']} 笔，无法与回测对照",
                "n_live_closed": 0, "n_baseline": baseline["n_trades"]}
    out: dict = {"available": True, "n_live_closed": live["n_closed"],
                 "n_baseline": baseline["n_trades"]}
    for key, live_k, base_k in (("median_pct", "median_pct", "median_pct"),
                                ("mean_pct", "mean_pct", "mean_pct"),
                                ("win_pct", "win_pct", "win_pct"),
                                ("hold_mean_days", "hold_mean_days", "hold_mean_days")):
        lv, bv = live.get(live_k), baseline.get(base_k)
        out[key] = {"live": lv, "baseline": bv,
                    "diff": (round(lv - bv, 3) if isinstance(lv, (int, float))
                             and isinstance(bv, (int, float)) else None)}
    return out


def _health(records: list[dict], as_of: str | None) -> dict:
    """★ 结算记录的健康检查 —— 专门盯「静默降级」（不是「文件不存在」）。

    已实测到的真实缺陷：`20261008` 那条在 09:04 结算、当日行情未发布 ⇒ 全部 `no_data`，
    但记录本身「存在 + 能解析 + 字段齐全」，任何存在性闸门都放行。
    """
    issues: list[dict] = []

    def _add(date, kind, detail):
        issues.append({"playbook_date": date, "kind": kind, "detail": detail})

    for rec in records:
        dt = str(rec.get("playbook_date") or "")
        det = rec.get("details") or []
        if len(det) != int(rec.get("n_orders") or 0):
            _add(dt, "明细条数不符",
                 f"details={len(det)} vs n_orders={rec.get('n_orders')}")
        n_closed = sum(1 for x in det if x.get("status") == "closed")
        if n_closed != int(rec.get("n_closed") or 0):
            _add(dt, "平仓计数不符", f"明细 {n_closed} vs 自述 {rec.get('n_closed')}")
        if as_of and str(rec.get("data_end") or "") < as_of:
            _add(dt, "结算落后于最新交易日",
                 f"data_end={rec.get('data_end')} < 最新交易日 {as_of} ⇒ 需重跑 settle")
        if det and all(x.get("status") in ("no_data", "pending") for x in det):
            _add(dt, "全部未结算",
                 "可能结算时刻早于当日行情发布（实测 20261008 即此例）⇒ 需重跑 settle")
        codes = [str(x.get("ts_code")) for x in det]
        dup = [c for c, n in Counter(codes).items() if n > 1]
        if dup:
            _add(dt, "同一日期重复标的", "、".join(dup))
        n_fill = sum(1 for x in det if x.get("status") in ("open", "closed"))
        want = round(100.0 * n_fill / len(det), 1) if det else 0.0
        if det and abs(want - float(rec.get("fill_rate_pct") or 0)) > 0.05:
            _add(dt, "成交率不符", f"明细 {want}% vs 自述 {rec.get('fill_rate_pct')}%")

    return {"ok": not issues, "n_issues": len(issues), "issues": issues}


# ─────────────────────────── 取价（可选联网） ───────────────────────────

def fetch_marks(records: list[dict], as_of: str | None) -> dict[str, dict]:
    """给**已成交**的仓位取日线：算浮盈 + 买入端「接飞刀」标记（纪律 44）。

    失败一律**降级留痕**（stderr + `quote_status`），绝不静默当成功（纪律 35③）。
    """
    targets: dict[str, str] = {}
    for rec in records:
        for d in rec.get("details") or []:
            if d.get("status") in ("open", "closed") and d.get("fill_date"):
                targets[str(d["ts_code"])] = min(
                    targets.get(str(d["ts_code"]), d["fill_date"]), d["fill_date"])
    if not targets:
        return {}
    try:
        from datahub.daily_history import load_one
        from datahub.rate_limit import get_pro
        pro = get_pro()
    except Exception as e:  # noqa: BLE001
        print(f"[ledger] ⚠ 取价不可用（{type(e).__name__}: {e}）⇒ 跳过浮盈计算",
              file=sys.stderr)
        return {c: {"quote_status": "unavailable"} for c in targets}

    end = as_of or datetime.now().strftime("%Y%m%d")
    out: dict[str, dict] = {}
    for code, start in sorted(targets.items()):
        try:
            bars = load_one(pro, code, start, end)
        except Exception as e:  # noqa: BLE001
            print(f"[ledger] ⚠ {code} 取价失败：{type(e).__name__}: {e}", file=sys.stderr)
            out[code] = {"quote_status": "error"}
            continue
        if not bars:
            out[code] = {"quote_status": "no_bars"}
            continue
        out[code] = {"quote_status": "ok",
                     "last_date": bars[-1]["trade_date"],
                     "last_close": bars[-1]["close"],
                     "entry_open": bars[0]["open"],
                     "entry_low": bars[0]["low"]}
    return out


def _enrich(records: list[dict], marks: dict[str, dict]) -> list[dict]:
    """把取价结果贴到明细上，并算浮盈 / 距止损止盈 / 接飞刀标记。"""
    rows: list[dict] = []
    for rec in records:
        for d in rec.get("details") or []:
            row = dict(d)
            row["playbook_date"] = rec.get("playbook_date")
            m = marks.get(str(d.get("ts_code"))) or {}
            row["quote_status"] = m.get("quote_status")
            fill = d.get("fill_px")
            if m.get("quote_status") == "ok":
                last = m.get("last_close")
                row["last_date"] = m.get("last_date")
                row["last_close"] = last
                if isinstance(fill, (int, float)) and fill and isinstance(last, (int, float)):
                    row["unrealized_gross_pct"] = round((last / fill - 1) * 100, 2)
                bl = d.get("buy_low")
                eo = m.get("entry_open")
                row["penetrated"] = (bool(bl) and isinstance(eo, (int, float))
                                     and eo > 0 and eo < bl)
                row["entry_open"] = eo
            if isinstance(fill, (int, float)) and fill:
                for k, out_k in (("stop_loss", "to_stop_pct"), ("take_profit_1", "to_tp_pct")):
                    v = d.get(k)
                    if isinstance(v, (int, float)) and v:
                        row[out_k] = round((v / fill - 1) * 100, 2)
            rows.append(row)
    rows.sort(key=lambda r: (str(r.get("playbook_date") or ""), str(r.get("ts_code") or "")))
    return rows


# ─────────────────────────── 组装 ───────────────────────────

def build_ledger(records: list[dict], as_of: str | None, baseline: dict | None,
                 marks: dict[str, dict] | None = None,
                 quotes_enabled: bool = True) -> dict:
    details = [d for rec in records for d in (rec.get("details") or [])]
    by_status = Counter(str(d.get("status")) for d in details)
    live = _live_stats(details)
    prog = sample_progress()
    marks = marks or {}
    positions = _enrich(records, marks)
    q_status = Counter(str(m.get("quote_status")) for m in marks.values())
    return {
        "schema": SCHEMA,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "as_of_trade_date": as_of,
        "max_hold_days": MAX_HOLD_DAYS,
        "progress": {
            "n_closed": prog["n_closed"], "target": prog["target"],
            "remaining": prog["remaining"], "frozen": prog["frozen"],
            "pct": round(100.0 * prog["n_closed"] / prog["target"], 1) if prog["target"] else None,
            "source": "scripts/daily_guard.py: sample_progress()（同源引用）",
        },
        "funnel": _funnel(records, by_status),
        "status_counts": dict(by_status),
        "quotes": {"enabled": quotes_enabled, "n_codes": len(marks),
                   "status_counts": dict(q_status)},
        "baseline": baseline,
        "live": live,
        "deviation": _deviation(live, baseline),
        "gap_monitor": {
            "n_gap_exits": sum(v for k, v in live["by_reason"].items() if k.endswith("_gap")),
            "n_tp_gap": live["by_reason"].get("tp_gap", 0),
            "n_stop_gap": live["by_reason"].get("stop_gap", 0),
            # ★ 未取价时必须是 None 而不是 0 —— 「没测」≠「测到 0 次」（纪律 22）。
            "n_penetrated_fills": (sum(1 for r in positions if r.get("penetrated"))
                                   if quotes_enabled else None),
            "n_filled_measured": (sum(1 for r in positions
                                      if r.get("quote_status") == "ok")
                                  if quotes_enabled else 0),
            "note": "买入端穿透＝成交日 open < buy_low（接飞刀）；符号随挂单池反转（纪律 44）",
        },
        "records": records,
        "positions": positions,
        "health": _health(records, as_of),
    }


def build(*, use_quote: bool = True) -> dict:
    records = load_settlement()
    baseline = load_baseline()
    try:
        as_of, _src = resolve_trade_date(None)
    except Exception as e:  # noqa: BLE001
        print(f"[ledger] ⚠ 无法解析最新交易日（{type(e).__name__}: {e}）⇒ as_of=None",
              file=sys.stderr)
        as_of = None
    marks = fetch_marks(records, as_of) if use_quote else {}
    return build_ledger(records, as_of, baseline, marks, quotes_enabled=use_quote)


# ─────────────────────────── 展示 ───────────────────────────

def _fmt(x, nd=2, pct=True, sign=True):
    if not isinstance(x, (int, float)):
        return "—"
    return (f"{x:+.{nd}f}%" if sign else f"{x:.{nd}f}%") if pct else f"{x:.{nd}f}"


def print_ledger(d: dict) -> None:
    p, f = d["progress"], d["funnel"]
    print("=" * 78)
    print(f"实盘样本台账  as_of={d['as_of_trade_date'] or '—'}  生成 {d['generated_at']}")
    print("=" * 78)
    print(f"冻结期进度：{p['n_closed']}/{p['target']} 笔已平仓"
          f"（还需 {p['remaining']} 笔；冻结{'生效中' if p['frozen'] else '已解除'}）")
    print(f"链路漏斗  ：推荐 {f['n_recommended']} → 可下单 {f['n_feasible']}"
          f" → 成交 {f['n_filled']} → 平仓 {f['n_closed']}")
    print(f"状态分布  ：{d['status_counts'] or '（空）'}")
    q = d.get("quotes") or {}
    print(f"取价状态  ：{'已启用' if q.get('enabled') else '未启用（--no-quote）'} "
          f"{q.get('status_counts') or ''}")

    b = d["baseline"]
    if b:
        print(f"回测基线  ：{b['source_file']}  窗口 {b['window']['start']}~{b['window']['end']}"
              f"  n={b['n_trades']}  胜率 {b['win_pct']}%  单笔中位 {_fmt(b['median_pct'])}")
    else:
        print("回测基线  ：不可用")

    print("-" * 78)
    print(f"{'计划日':<10}{'代码':<12}{'名称':<10}{'状态':<11}{'成交日':<10}{'成交价':>8}"
          f"{'现价':>8}{'浮盈':>9}{'距止损':>9}{'距止盈':>9}{'穿透':>5}")
    for r in d["positions"]:
        print(f"{str(r.get('playbook_date') or ''):<10}"
              f"{str(r.get('ts_code') or ''):<12}{str(r.get('name') or '')[:8]:<10}"
              f"{str(r.get('status')):<11}{str(r.get('fill_date') or '—'):<10}"
              f"{('%.2f' % r['fill_px']) if isinstance(r.get('fill_px'), (int, float)) else '—':>8}"
              f"{('%.2f' % r['last_close']) if isinstance(r.get('last_close'), (int, float)) else '—':>8}"
              f"{_fmt(r.get('unrealized_gross_pct')):>9}"
              f"{_fmt(r.get('to_stop_pct')):>9}{_fmt(r.get('to_tp_pct')):>9}"
              f"{('是' if r.get('penetrated') else ('否' if r.get('penetrated') is False else '—')):>5}")

    print("-" * 78)
    dv = d["deviation"]
    if dv.get("available"):
        print("实盘 vs 回测：")
        for k in ("median_pct", "mean_pct", "win_pct", "hold_mean_days"):
            v = dv[k]
            print(f"  {k:<16}实盘 {_fmt(v['live'])}  基线 {_fmt(v['baseline'])}  差 {_fmt(v['diff'])}")
    else:
        print(f"实盘 vs 回测：{dv.get('reason')}")

    h = d["health"]
    print("-" * 78)
    if h["ok"]:
        print(f"记录健康  ：✓ 无问题（{len(d['records'])} 个计划日）")
    else:
        print(f"记录健康  ：✗ {h['n_issues']} 个问题")
        for i in h["issues"]:
            print(f"  · [{i['playbook_date']}] {i['kind']}：{i['detail']}")
    print("=" * 78)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="实盘样本台账 + 偏差追踪（只读聚合）")
    ap.add_argument("--no-quote", action="store_true", help="跳过联网取价（离线可跑）")
    ap.add_argument("--out", default=str(LEDGER_FILE), help="输出 JSON 路径")
    args = ap.parse_args()

    d = build(use_quote=not args.no_quote)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    print_ledger(d)
    print(f"[ledger] → {out}")
    return 0 if d["health"]["ok"] else 0  # 台账有问题不等于运行失败，由报告呈现


if __name__ == "__main__":
    sys.exit(main())
