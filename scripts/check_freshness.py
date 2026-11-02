#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据新鲜度体检 —— 回答「这次 playbook 是基于最新数据跑的吗」。

为什么要有这个脚本
------------------
`build_playbook.py` 的输出会**静默复用三类可重建的派生物**：

  1. `reports/theme_pick_<date>.json`  —— 选股结果（由 engine.theme_pick 写）
  2. `data/daily/<code>.json`          —— 个股日线缓存（由 datahub.daily_history 写）
  3. `data/limit_up/ladder_<date>.json`—— 涨停梯队快照（由 quant.limit_up.engine 写）

这三者**都不会自动刷新**：playbook 拿到什么就是什么。若其中之一过期
（例如 ladder 是 16:56 抓失败的 0 涨停版本、或 daily 缓存只到前一日），
playbook 会照常跑通、照常出报告，但**数字是旧数据的**。

这是本项目的审计陷阱 130 / 139 家族：**"文件存在" ≠ "内容是最新的"**。
所以本脚本不与任何缓存判据做比对 —— 它**直接读盘上每个文件的真实数据终点**，
再与「目标交易日」对照。

用法
----
  python -m scripts.check_freshness --date 20260930
  python -m scripts.check_freshness --date 20260930 --json out.json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DAILY_DIR, DATA_DIR, REPORT_DIR  # noqa: E402

LADDER_DIR = DATA_DIR / "limit_up"


def _load(p: Path, default=None):
    """读 JSON；文件不存在/损坏返回 `default`（体检工具本身不能因坏文件崩溃）。"""
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def _rows_of(d) -> list:
    """兼容三种落盘结构：裸 list / {"rows": []} / {"data": []}。"""
    if isinstance(d, list):
        return d
    if isinstance(d, dict):
        for k in ("rows", "data", "records", "bars"):
            v = d.get(k)
            if isinstance(v, list):
                return v
    return []


def check_daily_cache(codes: list[str], target: str) -> dict:
    """逐只核对日线缓存的**最后一根 K 线日期**。"""
    stale, ok, missing = [], 0, []
    last_seen: dict[str, str] = {}
    for c in codes:
        f = DAILY_DIR / f"{c.replace('.', '_')}.json"
        if not f.exists():
            missing.append(c)
            continue
        rows = _rows_of(_load(f))
        if not rows:
            missing.append(c)
            continue
        last = str(rows[-1].get("trade_date", ""))
        last_seen[c] = last
        if last >= target:
            ok += 1
        else:
            stale.append({"code": c, "last": last, "n": len(rows)})
    return {"target": target, "n_checked": len(codes), "ok": ok,
            "stale": stale, "missing": missing, "last_seen": last_seen}


def check_pick(date: str) -> dict:
    """选股结果的落盘时间 + 内部声明的交易日。"""
    p = REPORT_DIR / f"theme_pick_{date}.json"
    if not p.exists():
        return {"exists": False, "path": str(p)}
    d = _load(p, {}) or {}
    mtime = datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")
    n_picks = sum(len(b.get("picks", []) or [])
                  for b in (d.get("themes", {}) or {}).values())
    return {"exists": True, "path": str(p), "mtime": mtime,
            "declared_date": d.get("date") or d.get("base_date"),
            "generated_at": d.get("generated_at"),
            "n_themes": len(d.get("themes", {}) or {}), "n_picks": n_picks}


def check_ladder(date: str) -> dict:
    """涨停梯队快照：文件时间 + 内部基础日 + 涨停家数（0 家 = 抓取失败）。"""
    p = LADDER_DIR / f"ladder_{date}.json"
    if not p.exists():
        return {"exists": False, "path": str(p)}
    d = _load(p, {}) or {}
    ov = d.get("overview", {}) or {}
    mtime = datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")
    n = ov.get("total_limit_up", 0)
    return {"exists": True, "path": str(p), "mtime": mtime,
            "base_date": d.get("base_date"), "total_limit_up": n,
            "max_boards": ov.get("max_boards", 0),
            "suspect_empty": n == 0,
            "ladders_n": len(d.get("ladders", []) or [])}


def check_playbook(date: str) -> dict:
    """体检当日计划书：是否存在、`mtime` / `generated_at`、闸门档位、订单行数、本金口径。

    ★ 同时给出 `mtime` 与 `generated_at`：前者是「文件什么时候被写」，
      后者是「内容自称的生成时间」—— 两者不一致说明文件被外部改动过。
    """
    p = REPORT_DIR / f"playbook_{date}.json"
    if not p.exists():
        return {"exists": False, "path": str(p)}
    d = _load(p, {}) or {}
    mtime = datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")
    return {"exists": True, "path": str(p), "mtime": mtime,
            "generated_at": d.get("generated_at"),
            "tier": (d.get("gate") or {}).get("tier"),
            "n_rows": len(((d.get("orders") or {}).get("rows")) or []),
            "capital": d.get("capital")}


def main() -> int:
    """CLI：只读体检（逐类列出数据终点 / 生成顺序 / 问题清单），**不修正任何数据**。

    `--date` **必填**（刻意不自动取：体检的对象是「你心里那个基准日」）。
    `--json` 把结果另存，便于与历史体检对比。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True, help="目标交易日（playbook 的 --date）")
    ap.add_argument("--json", default="", help="把体检结果另存为 JSON")
    args = ap.parse_args()
    date = args.date

    pb = check_playbook(date)
    pick = check_pick(date)
    ladder = check_ladder(date)

    # 待检查的个股：从 pick 里收集（这才是 playbook 实际用到的那些票）
    codes: list[str] = []
    pd_ = _load(REPORT_DIR / f"theme_pick_{date}.json", {}) or {}
    for b in (pd_.get("themes", {}) or {}).values():
        for p in (b.get("picks", []) or []):
            if p.get("ts_code"):
                codes.append(str(p["ts_code"]))
    codes = sorted(set(codes))
    daily = check_daily_cache(codes, date) if codes else {"n_checked": 0, "stale": [],
                                                          "missing": [], "ok": 0}

    # ---------- 判定 ----------
    problems: list[str] = []
    if not pb["exists"]:
        problems.append(f"playbook JSON 不存在 → 尚未对 {date} 跑过")
    if not pick.get("exists"):
        problems.append(f"theme_pick_{date}.json 不存在 → playbook 无法生成")
    elif pick.get("declared_date") and str(pick["declared_date"]) != date:
        problems.append(f"theme_pick 内部日期 {pick['declared_date']} ≠ 目标 {date}")
    if not ladder.get("exists"):
        problems.append(f"ladder_{date}.json 不存在 → 环境闸门的涨停判据不可用")
    else:
        if ladder.get("base_date") and str(ladder["base_date"]) != date:
            problems.append(f"ladder 内部基础日 {ladder['base_date']} ≠ 目标 {date}")
        if ladder.get("suspect_empty"):
            problems.append("ladder 涨停家数为 0 → 极可能是抓取失败（本项目实测过一次）")
    if daily.get("stale"):
        problems.append(f"{len(daily['stale'])} 只票的日线缓存终点 < {date}（价位算的是旧 K 线）")
    if daily.get("missing"):
        problems.append(f"{len(daily['missing'])} 只票没有日线缓存")

    # 派生物的生成顺序：playbook 应晚于 theme_pick
    order_ok = None
    if pb.get("exists") and pick.get("exists") and pb.get("mtime") and pick.get("mtime"):
        order_ok = pb["mtime"] >= pick["mtime"]

    out = {"date": date, "checked_at": datetime.now().isoformat(timespec="seconds"),
           "playbook": pb, "pick": pick, "ladder": ladder, "daily": daily,
           "playbook_newer_than_pick": order_ok,
           "problems": problems, "fresh": not problems}

    print("=" * 66)
    print(f"数据新鲜度体检 · 目标交易日 {date}")
    print("=" * 66)
    print(f"\n[1] 计划书      {pb.get('path', '—')}")
    if pb["exists"]:
        print(f"    生成于 {pb['generated_at']}  |  档位 {pb['tier']}  |  "
              f"{pb['n_rows']} 条  |  本金 {pb['capital']:,.0f}")
    print(f"\n[2] 选股结果    {pick.get('path', '—')}")
    if pick.get("exists"):
        print(f"    落盘 {pick['mtime']}  |  内部日期 {pick['declared_date']}  |  "
              f"{pick['n_themes']} 题材 / {pick['n_picks']} 候选")
    print(f"\n[3] 涨停梯队    {ladder.get('path', '—')}")
    if ladder.get("exists"):
        print(f"    落盘 {ladder['mtime']}  |  内部基础日 {ladder['base_date']}  |  "
              f"{ladder['total_limit_up']} 家涨停 / 最高 {ladder['max_boards']} 板  |  "
              f"{ladder['ladders_n']} 个题材梯队")
    print(f"\n[4] 个股日线缓存（playbook 实际用到的 {daily.get('n_checked', 0)} 只）")
    print(f"    终点 = {date} 的：{daily.get('ok', 0)} 只")
    if daily.get("stale"):
        print(f"    ⚠ 过期 {len(daily['stale'])} 只：")
        for s in daily["stale"][:10]:
            print(f"        {s['code']}  末根 {s['last']}  (共 {s['n']} 根)")
    if daily.get("missing"):
        print(f"    ⚠ 缺缓存 {len(daily['missing'])} 只：{daily['missing'][:10]}")
    if order_ok is not None:
        print(f"\n[5] 生成顺序    playbook 晚于 theme_pick：{'是' if order_ok else '否 ⚠'}")

    print("\n" + "-" * 66)
    if problems:
        print(f"结论：**不新鲜 / 有缺口**，{len(problems)} 个问题")
        for i, p in enumerate(problems, 1):
            print(f"  {i}. {p}")
    else:
        print("结论：**新鲜** —— 三类派生物的数据终点都 ≥ 目标交易日，"
              "playbook 可用。")
    print("-" * 66)
    print("\n注：本脚本只做**只读**对照，不会重跑或修正任何数据。"
          "发现过期请重跑对应上游（顺序：limit_up.engine → theme_pick → build_playbook）。")

    if args.json:
        Path(args.json).write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
        print(f"\n[json] → {args.json}")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
