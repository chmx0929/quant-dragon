#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 成分股快照（P0-A 治本路径）—— 为未来的 point-in-time 回测攒历史。

为什么需要
----------
`pro.ths_member()` **不提供 in_date/out_date**（2026-10-01 实测字段只有
`ts_code / con_code / con_name`）⇒ 同花顺概念**无法回溯**。
过去的历史成分**要不到了**，但从今天起的成分**可以攒下来**。

本脚本每个交易日把当前概念成分落盘到 `data/member_snapshots/ths_<YYYYMMDD>.json`。
攒够一年后，回测就能用「当时真实存在的成分」，彻底消除前视偏差。

用法
----
    E:/anaconda3/python.exe scripts/snapshot_members.py            # 快照全部概念
    E:/anaconda3/python.exe scripts/snapshot_members.py --top 40   # 只快照热门 40 个

建议挂到每日定时任务（与 build_playbook 同批），成本极低（~40 次接口调用）。

输出结构：
    {"date": "20260930", "n_themes": 40, "themes": {"房地产": {"code": "881398.TI",
      "members": ["000001.SZ", ...]}}, "generated_at": "..."}
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from datahub.freeze import REFUSED_STATUSES, frozen_write_json  # noqa: E402
from datahub.rate_limit import get_pro  # noqa: E402
from scripts import backtest_ab_tx as TX  # noqa: E402

SNAP_DIR = ROOT / "data" / "member_snapshots"


def snapshot(date: str, top: int = 40, include_all: bool = False) -> dict:
    """快照当日各题材的成分股 → `data/member_snapshots/ths_<date>.json`（为将来 PIT 攒历史）。

    ★ 必须每天跑：`ths_member` 只返回**当前**成分，历史成分无法回溯 ——
      今天不存，将来就永远无法做真正 point-in-time 的回测。
    ★ 题材按 `(-成分数, 代码)` 排序（确定性 tiebreak），否则「前 40 个」会随接口行序变化。
    """
    pro = get_pro()
    if include_all:
        idx = pro.ths_index()
        themes = [(str(r["ts_code"]), str(r["name"]), int(r.get("count") or 0))
                  for _, r in idx.iterrows()]
    else:
        themes = TX.pick_themes(pro, max_themes=top)
    themes.sort(key=lambda t: (-t[2], t[0]))  # 确定性 tiebreak（纪律 7）

    mcache: dict = {}
    out: dict[str, dict] = {}
    for code, name, _n in themes:
        mem = sorted(set(TX.members_of(pro, code, mcache)))
        if mem:
            out[name] = {"code": code, "members": mem}

    return {"date": date, "n_themes": len(out), "themes": out,
            "generated_at": datetime.now().isoformat(timespec="seconds")}


def main() -> int:
    """CLI：跑一次成分快照（`--top` 默认 40 个题材；`--all` 全量 2517 个，很慢）。

    ★ 产物按日命名并受冻结保护 ⇒ 跨日重写需要 `--force-refreeze`。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    from config.settings import resolve_trade_date
    ap = argparse.ArgumentParser(description="快照当前概念成分（为未来 PIT 回测攒历史）")
    ap.add_argument("--date", default=None, help="不传则取最近已完成交易日")
    ap.add_argument("--top", type=int, default=40)
    ap.add_argument("--all", action="store_true", help="快照全部概念（2517 个，慢）")
    ap.add_argument("--force-refreeze", action="store_true",
                    help="强制改写已封存（跨日）交易日的成分快照（默认拒绝）")
    args = ap.parse_args()

    # ★ `resolve_trade_date` 返回**元组** `(date, 来源说明)`，不是字符串。
    #   2026-10-01 实测踩坑：直接 `date = resolve_trade_date(args.date)` 后拿去拼文件名，
    #   产物变成 `ths_('20260930', '用户指定').json` —— 名字里带元组字面量，
    #   若进了每日任务会天天产生一个**新的垃圾文件**且互相不覆盖。
    #   （纪律 13：`--date` 不许硬编码；但用了统一解析后必须**取第一个元素**。）
    date, src = resolve_trade_date(args.date)
    print(f"[snap] 目标交易日 {date}（{src}）", file=sys.stderr)
    d = snapshot(date, args.top, args.all)
    SNAP_DIR.mkdir(parents=True, exist_ok=True)
    out = SNAP_DIR / f"ths_{date}.json"
    # ★ 内容冻结（2026-10-03）：`ths_member` 返回的是**当前**成分 —— 跨日重跑会让
    #   同一天的成分快照悄悄变化（这是一条**前视偏差**的源头，也是计划书漂移的根因之一）。
    #   所以已封存日期的快照不许被重跑覆盖。
    st, det = frozen_write_json(out, d, label="member_snapshot", artifact_date=date,
                                force=args.force_refreeze, indent=None)
    n_mem = sum(len(v["members"]) for v in d["themes"].values())
    if st in REFUSED_STATUSES:
        print(f"[snap] ⚠ 未更新 ths_{date}.json（{st}）—— 已保留旧文件；"
              f"确要改写请加 --force-refreeze", file=sys.stderr)
    print(f"[snap] {date}: {d['n_themes']} 个概念 / {n_mem} 条成分 → {out}（{st}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
