# -*- coding: utf-8 -*-
"""用本地分钟 parquet 重建 tail30 缓存（不再依赖 Tushare 抓取）。

P01 取 14:31 至 15:00 的 30 根分钟线首尾收盘，截断数据不落库。
旧版按行号计算的缓存只能提供待核对键，不能直接参与决策。

用法：python scripts/rebuild_tail30_cache.py
      python scripts/rebuild_tail30_cache.py --all
"""
from __future__ import annotations
import argparse, pickle, sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from datahub.pickle_io import write_pickle
from datahub.minute_io import tail30_return
from filelock import FileLock
CACHE_PATH = ROOT / "data" / "minute" / "tail30_checked.pkl"
MIN_DIR = ROOT / "data" / "minute" / "by_stock"
CANDS = ROOT / "artifacts" / "cands.json"


def tail30(day: str, code: str):
    p = MIN_DIR / (code.replace(".", "_") + ".parquet")
    if not p.exists():
        return None
    try:
        return _read_tail(p, day)
    except (OSError, ValueError, KeyError) as exc:
        print(f"[尾盘] {day} {code} 分钟文件不可读：{type(exc).__name__}", file=sys.stderr)
        return None


def _read_tail(p, day):
    # 字符串列可先按交易日下推过滤，避免反复解析每只股票五年的分钟记录。
    import pyarrow.parquet as pq
    import pyarrow as pa
    field = pq.read_schema(p).field("trade_time").type
    filters = None
    if pa.types.is_string(field) or pa.types.is_large_string(field):
        date = pd.Timestamp(day).strftime("%Y-%m-%d")
        filters = [("trade_time", ">=", date), ("trade_time", "<", date + " 23:59:59")]
    elif pa.types.is_timestamp(field) and not field.tz:
        date = pd.Timestamp(day)
        filters = [("trade_time", ">=", date), ("trade_time", "<", date + pd.Timedelta(days=1))]
    df = pd.read_parquet(p, columns=["trade_time", "close"], filters=filters)
    return tail30_return(df, day)


def update_cache(path: Path, values: dict, *, invalid=None) -> int:
    """合并本次取得的分钟收益，保留并行选股或重建任务补齐的其他记录。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", timeout=15):
        cache = pickle.loads(path.read_bytes()) if path.exists() else {}
        for key, stale in (invalid or {}).items():
            # 重检失败只移除检查时的旧值，保留期间其他任务补到的新报价。
            if cache.get(key) == stale:
                cache.pop(key, None)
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
    old = CACHE_PATH.with_name("tail30_cache.pkl")
    keys = set(cache)
    if old.exists():
        keys.update(pickle.loads(old.read_bytes()))
    pairs.extend(tuple(k.split("_", 1)) for k in sorted(keys))
    seen = list(dict.fromkeys(pairs))
    todo = [(d, c) for d, c in seen if a.all or f"{d}_{c}" not in cache]
    print(f"候选对 {len(seen)} 待补 {len(todo)} 已有 {len(cache)}", flush=True)
    updates, invalid = {}, {}
    for i, (d, c) in enumerate(todo, 1):
        v = tail30(d, c)
        if v is not None:
            updates[f"{d}_{c}"] = v
        elif a.all and f"{d}_{c}" in cache:
            invalid[f"{d}_{c}"] = cache[f"{d}_{c}"]
        if i % 200 == 0:
            print(f"  {i}/{len(todo)} ok={len(updates)}", flush=True)
    total = update_cache(CACHE_PATH, updates, invalid=invalid) if updates or invalid else len(cache)
    print(f"[done] 补 {len(updates)}/{len(todo)}，缓存共 {total} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
