#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A21337 同群分类选股实验：as-of 同群组 + 组等权趋势/组内同伴，沿用 A21337 原规则。

本脚本是研究分支原型：
  - 用 links.json 中每个交易日已确认的最新价格波段作为同群组；
  - 把 A21337 的“概念趋势/同概念同伴/强同群”替换为组等权趋势/组内同伴；
  - 保留本人财报/来源证据、市场门、分支与 A21337 的 S19/S20 规则；
  - 复用 anchor_extension.stock 的 A21337 规则，只替换 frame 的组级字段；
  - 不修改 live 计划/飞书；为取得 frame 会重建 forward 20261216，结束后恢复原产物。
"""
from __future__ import annotations

import argparse
import json
import shutil
import time
from pathlib import Path

import sys
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from research.p01.business_grid.discovery import (
    anchor_extension as ae,
    forward_choices as fc,
    forward_panel as fp,
)

FWD = ROOT / "artifacts/p01_business_replacement_20261215/discovery/reviewed/gross/strict/forward"


def asof_frame(frame: pd.DataFrame, waves: list, codes: list, days: list):
    """按交易日 t 把最新已确认 wave 映射为组，替换组级字段；返回 (frame, group_concept)。

    本人证据字段 sources/supports/proof/ranked/verified/ratio 保留；
    组级趋势通过 group_concept 字典交给 panel.aligned 读取，避免 k 超出 323 概念索引。
    """
    out = frame.copy()
    T = len(days)
    wave_ids = sorted({int(w["wave"]) for w in waves})
    key_gid = {("W", wid): i for i, wid in enumerate(wave_ids)}
    next_gid = [len(wave_ids)]
    codes_set = [str(c) for c in codes]
    def gid_for(key):
        if key not in key_gid:
            key_gid[key] = next_gid[0]; next_gid[0] += 1
        return key_gid[key]
    # 预建所有 t 的最新 wave
    assign = {}
    for t in sorted(out.t.unique()):
        latest = {}
        for w in waves:
            if int(w["confirmed"]) <= int(t):
                for j in w["members"]:
                    latest[int(j)] = int(w["wave"])
        assign[int(t)] = latest
    # 先确定全局组数
    for t, g in out.groupby("t", sort=False):
        latest = assign[int(t)]
        for j in g.j.to_numpy(int):
            if int(j) in latest:
                gid_for(("W", latest[int(j)]))
            else:
                gid_for(("S", int(j)))
    G = next_gid[0]
    keys = ["r1", "r3", "r5", "r10", "r20", "r60", "ma5", "ma7", "ma10", "ma20", "ma60",
            "high20", "std20", "bull", "normal", "prior5"]
    gc = {name: np.zeros((T, G), dtype=np.float32) for name in keys}
    for t, g in out.groupby("t", sort=False):
        latest = assign[int(t)]
        gid_series = []
        for j in g.j.to_numpy(int):
            if int(j) in latest:
                gid_series.append(gid_for(("W", latest[int(j)])))
            else:
                gid_series.append(gid_for(("S", int(j))))
        gids = pd.Series(gid_series, index=g.index)
        tmp = g.copy(); tmp["_gid"] = gids
        rg = tmp.groupby("_gid")
        stats = {}
        for gid, part in rg:
            n = len(part)
            p = part.price.to_numpy(float); ma5 = part.ma5.to_numpy(float); ma7 = part.ma7.to_numpy(float)
            ma10 = part.ma10.to_numpy(float); ma20 = part.ma20.to_numpy(float); ma60 = part.ma60.to_numpy(float)
            def ratio_ma(ma):
                with np.errstate(invalid="ignore", divide="ignore"):
                    v = np.nanmean(np.where(ma > 0, p / ma - 1.0, 0.0))
                return float(v) if np.isfinite(v) else 0.0
            c_ma5 = ratio_ma(ma5); c_ma7 = ratio_ma(ma7); c_ma10 = ratio_ma(ma10)
            c_ma20 = ratio_ma(ma20); c_ma60 = ratio_ma(ma60)
            r1 = float(part.r1.mean()); r3 = float(part.r3.mean()); r5 = float(part.r5.mean())
            r10 = float(part.r10.mean()); r20 = float(part.r20.mean()); r60 = float(part.r60.mean())
            stats[int(gid)] = dict(n=n, r1=r1, r3=r3, r5=r5, r10=r10, r20=r20, r60=r60,
                                   ma5=c_ma5, ma7=c_ma7, ma10=c_ma10, ma20=c_ma20, ma60=c_ma60,
                                   high20=float(part.high20.mean()), std20=float(part.std20.mean()),
                                   bull=1.0 if c_ma20 > 0 else 0.0, normal=1.0, prior5=r5)
            # frame 行级字段
            idxs = part.index
            out.loc[idxs, "k"] = int(gid)
            out.loc[idxs, "same"] = n; out.loc[idxs, "theme_n"] = n
            out.loc[idxs, "group_ret"] = r1; out.loc[idxs, "group_up"] = float((part.r1 > 0).mean())
            out.loc[idxs, "participation"] = float((part.r1 > 0).mean())
            out.loc[idxs, "companions"] = n - 1
            out.loc[idxs, "c_r1"] = r1; out.loc[idxs, "c_r5"] = r5; out.loc[idxs, "c_r20"] = r20
            out.loc[idxs, "c_ma5"] = c_ma5; out.loc[idxs, "c_ma20"] = c_ma20
            out.loc[idxs, "c_bull"] = 1.0 if c_ma20 > 0 else 0.0
            out.loc[idxs, "weak"] = 1.0 if (c_ma20 <= 0 or r5 <= 0) else 0.0
            out.loc[idxs, "strong"] = 1.0 if (c_ma20 > 0 and r5 > 0 and float((part.r1 > 0).mean()) >= 0.5) else 0.0
            out.loc[idxs, "agree"] = 1.0; out.loc[idxs, "clear"] = 1.0
            out.loc[idxs, "corr_best"] = 0.5; out.loc[idxs, "corr_second"] = 0.4
        for gid, st in stats.items():
            for name in keys:
                gc[name][int(t), int(gid)] = float(st[name])
    out["k"] = out["k"].astype(np.int32)
    return out, gc


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--date", default="20261216")
    args = ap.parse_args()
    day = args.date
    fdir = FWD / day
    backup = ROOT / "artifacts" / ("_fwd_bak_" + day)
    if backup.exists():
        shutil.rmtree(backup)
    shutil.copytree(fdir, backup)
    try:
        t0 = time.time()
        a = fp.build(day)
        frame = fc.join(a, a.cut - 29)
        waves = json.loads((fdir / "links.json").read_text(encoding="utf-8"))["values"]
        m, s = ae.plan()
        sides = s.loc[[m.loc["A21337", "yes"], m.loc["A21337", "no"]]]
        baseline = ae.stock(a, frame, sides)
        mod, gc = asof_frame(frame, waves, list(a.p.codes), list(a.p.days))
        a.concept = gc
        group = ae.stock(a, mod, sides)
        dates = [str(x) for x in a.p.days[a.begin:a.stop]]
        rows = []
        for pos, leg in enumerate(sides.itertuples()):
            for ti, dt in enumerate(dates):
                b = int(baseline[pos, ti]); g = int(group[pos, ti])
                if b >= 0 or g >= 0:
                    rows.append({"date": dt, "side": int(leg.expert), "branch": int(leg.branch),
                                 "baseline": str(a.p.codes[b]) if b >= 0 else "",
                                 "group": str(a.p.codes[g]) if g >= 0 else ""})
        out = {
            "date": day,
            "method": "asof_price_wave_group_plus_a21337_rules",
            "frame_rows": int(len(frame)),
            "sides": [{"expert": int(r.expert), "branch": int(r.branch)} for r in sides.itertuples()],
            "baseline_candidates": int((baseline >= 0).sum()),
            "group_candidates": int((group >= 0).sum()),
            "last_day_baseline": {int(r.expert): (str(a.p.codes[baseline[i, -1]]) if baseline[i, -1] >= 0 else "") for i, r in enumerate(sides.itertuples())},
            "last_day_group": {int(r.expert): (str(a.p.codes[group[i, -1]]) if group[i, -1] >= 0 else "") for i, r in enumerate(sides.itertuples())},
            "events": rows,
            "elapsed": round(time.time() - t0, 1),
            "note": "仅研究分支；未改 live 计划/飞书；历史回测尚未重跑；市场门沿用 A21337。",
        }
        path = ROOT / "data/live/a21337" / ("group_selection_" + day + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(out, ensure_ascii=False, indent=2) + chr(10), encoding="utf-8")
        print(json.dumps({k: v for k, v in out.items() if k != "events"}, ensure_ascii=False, indent=2))
        print("events sample", rows[:6])
        print("out", path)
    finally:
        shutil.rmtree(fdir)
        shutil.copytree(backup, fdir)
        shutil.rmtree(backup)
        print("forward restored", file=sys.stderr)


if __name__ == "__main__":
    main()
