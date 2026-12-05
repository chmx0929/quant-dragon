# -*- coding: utf-8 -*-
"""分钟 parquet 规范化：全局时间升序 + 去重 + float32 + 生成 MANIFEST。

为什么：早期写入是「分块追加」，每个交易日内 15:00→09:30 倒序、块间升序 ⇒ 整体非单调。
        这导致过一次真实错误结论（把「次日开盘」读成「当日收盘 bar 的开盘」）。
        规范化后任何读取方式都不会再踩坑。

用法：
  python scripts/normalize_minutes.py            # 全量（跳过近 30 分钟被写过的文件=正在补拉）
  python scripts/normalize_minutes.py --all      # 含全部
  python scripts/normalize_minutes.py --check    # 只检查是否已升序，不改
"""
from __future__ import annotations
import argparse, json, sys, time
from pathlib import Path

import pandas as pd

ROOT = Path(r"E:/quant-dragon")
MIN_DIR = ROOT / "data" / "minute" / "by_stock"
MANIFEST = ROOT / "data" / "minute" / "MANIFEST.json"
FLOAT_COLS = ("open", "high", "low", "close")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="不跳过近期写入的文件")
    ap.add_argument("--check", action="store_true", help="只检查，不改写")
    ap.add_argument("--min-age-min", type=int, default=30)
    a = ap.parse_args()

    files = sorted(MIN_DIR.glob("*.parquet"))
    now = time.time()
    todo = []
    for f in files:
        if not a.all and (now - f.stat().st_mtime) < a.min_age_min * 60:
            continue
        todo.append(f)
    print(f"总 {len(files)} 个文件，本次处理 {len(todo)} 个", flush=True)

    unsorted_cnt = 0
    changed = 0
    entries = []
    t0 = time.time()
    for n, f in enumerate(todo, 1):
        try:
            df = pd.read_parquet(f)
        except Exception as exc:  # noqa: BLE001
            print(f"  [fail] {f.name}: {type(exc).__name__}", flush=True)
            continue
        df["trade_time"] = pd.to_datetime(df["trade_time"])
        is_sorted = bool(df["trade_time"].is_monotonic_increasing)
        if not is_sorted:
            unsorted_cnt += 1
        if not a.check:
            out = df.drop_duplicates(subset=["trade_time"]).sort_values("trade_time")
            for c in FLOAT_COLS:
                if c in out.columns:
                    out[c] = out[c].astype("float32")
            if (not is_sorted) or len(out) != len(df):
                tmp = f.with_suffix(".parquet.tmp")
                out.to_parquet(tmp, index=False)
                tmp.replace(f)
                changed += 1
                df = out
        entries.append({"file": f.name, "rows": int(len(df)),
                        "start": str(df["trade_time"].min())[:19],
                        "end": str(df["trade_time"].max())[:19],
                        "bytes": f.stat().st_size})
        if n % 200 == 0:
            print(f"  {n}/{len(todo)} 已改写 {changed} 个，耗时 {time.time()-t0:.0f}s", flush=True)
    if not a.check:
        MANIFEST.parent.mkdir(parents=True, exist_ok=True)
        MANIFEST.write_text(json.dumps({"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                        "n_files": len(entries), "files": entries},
                                       ensure_ascii=False), encoding="utf-8")
    print(f"[done] 处理 {len(todo)}，原非升序 {unsorted_cnt}，已改写 {changed}，耗时 {time.time()-t0:.0f}s")
    if not a.check:
        print(f"[manifest] {MANIFEST}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
