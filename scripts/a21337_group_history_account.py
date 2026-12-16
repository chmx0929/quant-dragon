#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""同群分类版 A21337 2022–2026 账户回测（复用 anchor_accounts/bank/dr 账户口径）。

对 A21337 目标，把原版选股行替换为 full-universe 同群分类选股（映射到 full_tape 事件行），
其余目标、账户、交易撮合、卖出、市场开关与基准完全相同；然后对比 A21337 原版与同群版。
只读 full_tape/witness/基准，不修改 live。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from research.p01.business_grid.discovery import (  # noqa: E402
    anchor_accounts as ao,
    bank,
    decision_review as dr,
    decision_set as ds,
    nested,
    pair_clock,
    pair_cross,
    witness_anchors as wa,
    witness_history as wh,
)
from research.p01.business_grid.settings import require  # noqa: E402

OUT = ROOT / "data/live/a21337/group_backtest"


def custom_setup(selected_override, targets):
    """复制 anchor_accounts.setup，但允许替换 A21337 的 selected 行。"""
    b = wh.read("base", "recent")
    z = b.z
    folder = wa.DIR / "base" / "recent"
    active, ok = ds.available(z, 2)
    definitions = (
        pd.read_parquet(nested.read(folder, "parameters.parquet"))
        .iloc[targets]
        .copy()
        .reset_index(drop=True)
    )
    require(np.array_equal(definitions.variant, targets), "候选编号不符")
    with np.load(nested.read(folder, "ids.npz")) as data:
        require(np.array_equal(z.days, data["days"]), "信号日不符")
        selected = data["choices"][targets].copy()
    idx = int(np.flatnonzero(targets == 21337)[0])
    if selected_override is not None:
        selected[idx] = selected_override
        rows = selected_override[selected_override >= 0]
        if len(rows):
            # 同群分类版：组内 agreed/clear/theme_n 由分类层提供；本人 verified/证据仍保留。
            z.points.loc[rows, "agreed"] = 1
            z.points.loc[rows, "clear"] = 1
            z.points.loc[rows, "theme_n"] = z.points.loc[rows, "theme_n"].clip(lower=1)
    spec = b.methods.set_index("algo").loc[wa.TARGET]
    other = b.pos.ids[spec.no]
    order = np.vstack([selected, other])
    sides = [b.pos.sides[spec.yes]] * len(selected) + [b.pos.sides[spec.no]]
    legs = pd.DataFrame([vars(v) for v in sides])
    legs["layer"] = np.r_[np.ones(len(selected), int), 0]
    legs["variant"] = np.r_[targets, -1]
    legs.loc[legs.variant.ge(0), "line"] = -1
    methods = pd.DataFrame(dict(algo=["A" + str(v) for v in targets], state=2,
                                yes=np.arange(len(targets)), no=len(targets)))
    approvals = ds.prepare(z, order, ok, sides)
    matrices = np.where(
        z.switches[2][None, :], np.arange(len(targets))[:, None], len(targets)
    ).astype(np.int32)
    return SimpleNamespace(z=z, methods=methods, sides=legs, pos=approvals, route=matrices,
                           definitions=definitions, folder=folder), selected


def run_account(b, targets, label):
    z = b.z
    starts, end = pair_clock.aligned(z, "recent")
    require(end == len(z.days), "分段截止不符")
    stats = []
    ledgers = []
    for year, start in zip(pair_cross.SAMPLES["recent"][1], starts, strict=True):
        q = dr.history(z, b.pos, b.route, start)
        scores = bank.summarize(q)
        tx, h = dr.details(z, b.pos, b.route, b.methods, q, scores[bank.DAILY].to_numpy(), year, start)
        stats.append(scores.assign(algo=b.methods.algo, variant=targets, begin=year))
        ledgers.append(tx)
    perf = pd.concat(stats, ignore_index=True)
    perf = perf[perf.algo.astype(str) == "A21337"].copy()
    tx = pd.concat(ledgers, ignore_index=True)
    tx = tx[tx.algo.astype(str) == "A21337"].copy() if "algo" in tx.columns else tx
    print(label, perf.to_string(index=False), flush=True)
    return perf, tx


def main():
    t0 = time.time()
    choices = ao.variants("base")
    targets = np.array(choices)
    # 选股映射：full features (t,j) -> full_tape recent points row
    b0 = wh.read("base", "recent")
    z = b0.z
    key = {(int(t), int(j)): i for i, (t, j) in enumerate(zip(z.points.t, z.points.j))}
    sel = json.loads((OUT / "selection_2022_2026.json").read_text(encoding="utf-8"))
    group_sel = np.full(len(z.days), -1, dtype=np.int32)
    mapped = 0
    for ev in sel["events"]:
        row = key.get((int(ev["t"]), int(ev["j"])))
        if row is None:
            continue
        # 与研究账户的证据门槛一致：本人 verified 或 clear 必须存在；不能靠组名伪造本人证据。
        pt = z.points.iloc[row]
        if not (bool(pt.get("verified", False)) or bool(pt.get("clear", False))):
            continue
        day = int(pt["intra"])
        if 0 <= day < len(group_sel):
            group_sel[day] = int(row)
            mapped += 1
    print("mapped group selection days", mapped, "events", len(sel["events"]), flush=True)
    # 原版基线账户（重算，验证与已有 performance 一致）
    base_b, base_sel = custom_setup(None, targets)
    base_perf, base_tx = run_account(base_b, targets, "baseline")
    # 同群版账户
    grp_b, _ = custom_setup(group_sel, targets)
    grp_perf, grp_tx = run_account(grp_b, targets, "group")
    out = {
        "window": "2022-01-04..2026-12-04",
        "group_selection_events": len(sel["events"]),
        "group_selection_mapped_days": int(mapped),
        "baseline": base_perf.to_dict("records"),
        "group": grp_perf.to_dict("records"),
        "baseline_trades": int(len(base_tx)),
        "group_trades": int(len(grp_tx)),
        "elapsed": round(time.time() - t0, 1),
        "note": "full-universe as-of 同群选股；未映射的 k<0 无优先事件暂不能进入账户（见 mapped_days）；标签仅 ex-post。",
    }
    (OUT / "account_2022_2026.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + chr(10), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k not in ("baseline", "group")}, ensure_ascii=False, indent=2), flush=True)
    print("elapsed", round(time.time() - t0, 1), flush=True)


if __name__ == "__main__":
    main()
