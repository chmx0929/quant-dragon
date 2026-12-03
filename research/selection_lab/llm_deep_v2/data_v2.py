#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v2 数据集：把 2022-2023 新候选（build_plans 重建）映射进 panel 索引，
统一成 numpy 数组，供模型训练/评测使用。

产出 research/selection_lab/llm_deep_v2/cand_v2.pkl：
  train : 训练期候选池（pt1 生产同分布 + pt3 超集增广）
  test  : 测试期候选（与 llm_deep 完全同一份 = panel['cand']，2024+ pt1）
  FCOL  : 过滤特征列名
严格 PIT：标签窗口 t+1+h 必须落在训练期末内（在训练时按折施加）
"""
from __future__ import annotations
import pickle, sys, time
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
V2 = ROOT / "research/selection_lab/llm_deep_v2"
PANEL = ROOT / "research/selection_lab/llm_deep/panel.pkl"
HIST = V2 / "rows_hist.pkl"
OUT = V2 / "cand_v2.pkl"

FCOL = ["heat", "streak", "turnover", "atr_pct", "dist20", "mom3", "ret5", "rel_pct",
        "lnamt", "lncirc", "vr", "pct", "gap", "close_pos", "c3_rank", "idx_pct",
        "regime_up", "regime_down", "net_inflow_5d", "ma20_abs"]


def _pack(rows, days, di, ci, themes, ti):
    n = len(rows)
    day = np.full(n, -1, np.int32); code = np.full(n, -1, np.int32)
    th = np.full(n, -1, np.int16); F = np.full((n, len(FCOL)), np.nan, np.float32)
    for i, r in enumerate(rows):
        d = di.get(str(r["signal_date"]))
        c = ci.get(str(r["code"]))
        if d is None or c is None:
            continue
        day[i] = d; code[i] = c
        th[i] = ti.get(str(r.get("theme", "")), -1)
        for j, nm in enumerate(FCOL):
            v = r.get(nm)
            F[i, j] = float(v) if v is not None else np.nan
    return {"day": day, "code": code, "theme": th, "F": F}


def main():
    t0 = time.time()
    panel = pickle.loads(PANEL.read_bytes())
    hist = pickle.loads(HIST.read_bytes())
    days = panel["days"]; di = {d: i for i, d in enumerate(days)}
    codes = panel["codes"]; ci = {c: i for i, c in enumerate(codes)}
    themes = panel["themes"]; ti = {t: i for i, t in enumerate(themes)}
    # ---- 训练候选：pt1 全量 + pt3 补集 ----
    pt1 = [r for d in sorted(hist["pt1"]) for r in hist["pt1"][d]]
    A = _pack(pt1, days, di, ci, themes, ti)
    assert (A["day"] >= 0).all() and (A["code"] >= 0).all(), "pt1 有行映射出界"
    seen = set(zip(A["day"].tolist(), A["code"].tolist()))
    pt3 = [r for d in sorted(hist["pt3"]) for r in hist["pt3"][d]]
    extra = [r for r in pt3 if (di.get(str(r["signal_date"])), ci.get(str(r["code"]))) not in seen
             and str(r["signal_date"]) in di and str(r["code"]) in ci]
    B = _pack(extra, days, di, ci, themes, ti)
    ok = B["day"] >= 0
    B = {k: v[ok] for k, v in B.items()}
    train = {k: np.concatenate([A[k], B[k]]) for k in A}
    train["is_pt1"] = np.concatenate([np.ones(len(A["day"]), np.float32),
                                      np.zeros(len(B["day"]), np.float32)])
    # 训练集按 (day,code) 去重（pt3 可能同一天同 code 重复？不会，但保险）
    key = train["day"].astype(np.int64) * 100000 + train["code"]
    _, uniq = np.unique(key, return_index=True)
    uniq = np.sort(uniq)
    train = {k: v[uniq] for k, v in train.items()}
    # ---- 测试候选：与 v1/基线完全同口径 ----
    test = _pack(panel["cand"], days, di, ci, themes, ti)
    print("[data] pt1", len(A["day"]), "pt3extra", len(B["day"]), "train", len(train["day"]),
          "test", len(test["day"]), flush=True)
    for nm, m in (("train", train), ("test", test)):
        c = {}
        for y in np.unique(m["day"] // 250):
            pass
        yrs = [days[i][:4] for i in m["day"]]
        for y in sorted(set(yrs)):
            c[y] = yrs.count(y)
        print(f"[data] {nm} by year {c}", flush=True)
    both = set(zip(test["day"].tolist(), test["code"].tolist()))
    tr = set(zip(train["day"].tolist(), train["code"].tolist()))
    print(f"[data] test rows in train pool: {len(both & tr)}/{len(both)}", flush=True)
    out = {"days": days, "codes": codes, "themes": themes, "FCOL": FCOL,
           "train": train, "test": test,
           "labels": panel["EX"], "built": time.strftime("%Y-%m-%d %H:%M:%S")}
    # 只存必要字段，R/STAT/CTX 直接从 panel.pkl 读
    OUT.write_bytes(pickle.dumps(out, protocol=4))
    print(f"[data] saved {OUT} {OUT.stat().st_size/1e6:.1f}MB {time.time()-t0:.0f}s", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
