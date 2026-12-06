# -*- coding: utf-8 -*-
"""用本地分钟 parquet 重建 tail30 缓存（不再依赖 Tushare 抓取）。

背景（2026-12-05）：回测旧默认「缓存未命中 ⇒ 无过滤放行」，而实盘 pick_v7 会在线抓取并拦截
⇒ 口径分叉、回测虚高（93 笔/+3169.07% vs 真实 91 笔/+2562.22%）。
本脚本把缓存补全到「所有历史候选对」都覆盖，避免依赖运行期放行。

用法：python scripts/rebuild_tail30_cache.py
      python scripts/rebuild_tail30_cache.py --all
"""
from __future__ import annotations
import argparse, math, pickle, sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from datahub.pickle_io import write_pickle
from filelock import FileLock
CACHE_PATH = ROOT / "data" / "minute" / "tail30_cache.pkl"
MIN_DIR = ROOT / "data" / "minute" / "by_stock"
CANDS = ROOT / "artifacts" / "cands.json"


def tail30(day: str, code: str):
    p = MIN_DIR / (code.replace(".", "_") + ".parquet")
    if not p.exists():
        return None
    df = pd.read_parquet(p, columns=["trade_time", "close"])
    tt = pd.to_datetime(df["trade_time"])
    sub = df.loc[tt.dt.strftime("%Y%m%d") == day].sort_values("trade_time")
    if len(sub) < 200:
        return None
    px = sub["close"].astype(float).values
    if not (math.isfinite(px[-30]) and px[-30] > 0 and math.isfinite(px[-1]) and px[-1] > 0):
        return None
    return float((px[-1] / px[-30] - 1) * 100)


def update_cache(path: Path, values: dict) -> int:
    """合并本次取得的分钟收益，保留并行选股或重建任务补齐的其他记录。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", timeout=15):
        cache = pickle.loads(path.read_bytes()) if path.exists() else {}
        cache.update(values)
        write_pickle(path, cache)
        return len(cache)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    cache = pickle.loads(CACHE_PATH.read_bytes()) if CACHE_PATH.exists() else {}
    pairs = []
    if CANDS.exists():
        import json
        pairs = [(str(d), str(c)) for d, c in json.loads(CANDS.read_text(encoding="utf-8"))]
    else:
        for k in cache:
            d, c = k.split("_", 1)
            pairs.append((d, c))
    seen = list(dict.fromkeys(pairs))
    todo = [(d, c) for d, c in seen if a.all or f"{d}_{c}" not in cache]
    print(f"候选对 {len(seen)} 待补 {len(todo)} 已有 {len(cache)}", flush=True)
    updates = {}
    for i, (d, c) in enumerate(todo, 1):
        v = tail30(d, c)
        if v is not None:
            updates[f"{d}_{c}"] = round(v, 4)
        if i % 200 == 0:
            print(f"  {i}/{len(todo)} ok={len(updates)}", flush=True)
    total = update_cache(CACHE_PATH, updates) if updates else len(cache)
    print(f"[done] 补 {len(updates)}/{len(todo)}，缓存共 {total} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
