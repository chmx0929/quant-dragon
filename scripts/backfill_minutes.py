# -*- coding: utf-8 -*-
"""A 股主板非 ST（回测股票池）历史分钟数据全量备份。

⚠ 产出 parquet 为**分块追加**：交易日内 15:00→09:30 倒序、块间升序 ⇒ 整体非时间升序。
   读取请用 `datahub/minute_io.py::load_bars()`（自动排序/去重），勿用 iloc[0]/[-1] 推断时点。

策略：
  · 每只股票按 ~30 天一段请求（stk_mins 单次上限 8000 行 ≈ 33 天）
  · 落盘 data/minute/<ts_code>.parquet（逐股票增量追加）
  · 断点续跑：已有文件里最后的 trade_time 之后继续
  · 并发 4，失败重试 2 次

用法：
  python scripts/backfill_minutes.py --years 1          # 最近 1 年
  python scripts/backfill_minutes.py --start 20240101 --end 20261203
  python scripts/backfill_minutes.py --limit 50         # 只跑前 50 只（试跑）
"""
from __future__ import annotations
import argparse, gc, pickle, sys, time
from datetime import datetime
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data" / "minute" / "by_stock"
PROG = ROOT / "data" / "minute" / "backfill_progress.json"


def universe() -> list[str]:
    import json
    import sys as _s
    _s.path.insert(0, str(ROOT))
    from config import v7 as V7
    mkt = pickle.loads(sorted((ROOT / "data" / "backtest" / "cache").glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    names = {k: v.get("name", "") for k, v in
             pickle.loads((ROOT / "data" / "backtest" / "cache" / "pit_stock_meta.pkl").read_bytes())["stocks"].items()}
    days = sorted(str(k) for k in mkt)
    last = days[-1]
    codes = [c for c in mkt[last] if not V7.is_excluded_code(c)
             and "ST" not in names.get(c, "") and "退" not in names.get(c, "")]
    return sorted(codes)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="")
    ap.add_argument("--end", default="")
    ap.add_argument("--years", type=float, default=1.0)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--max-stocks", type=int, default=0, help="本次最多处理 N 只（0=不限；用于分批重启避免句柄耗尽）")
    ap.add_argument("--universe", default="pool", choices=("pool", "all"),
                    help="pool=主板非ST池；all=全市场（历史并集，与日线对齐）")
    ap.add_argument("--chunk-days", type=int, default=33)
    ap.add_argument("--shard", default="0/1", help="分片：i/N，例如 0/6")
    a = ap.parse_args()
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    end = a.end or datetime.now().strftime("%Y%m%d")
    if a.start:
        start = a.start
    else:
        y = int(end[:4]) - int(a.years)
        start = f"{y}{end[4:]}"
    if a.universe == "all":
        # ★ 2026-12-04 优化：原来每次都要 unpickle 690MB 的 marketx 求全市场并集（单进程占 4GB+），
        #   3 分片并发时把系统内存打爆（WinError 1450）。改为缓存代码清单（<1MB）。
        _uc = ROOT / "data" / "minute" / "_universe_all.json"
        if _uc.exists():
            import json as _js2
            codes = _js2.loads(_uc.read_text(encoding="utf-8"))
        else:
            _mkt = pickle.loads(sorted((ROOT / "data" / "backtest" / "cache").glob("marketx_20220104_*.pkl"))[-1].read_bytes())
            _set = set()
            for _d, _row in _mkt.items():
                _set.update(_row.keys())
            codes = sorted(_set)
            _uc.parent.mkdir(parents=True, exist_ok=True)
            import json as _js2
            _uc.write_text(_js2.dumps(codes), encoding="utf-8")
            del _mkt
    else:
        codes = universe()
    if "/" in a.shard:
        _i, _n = a.shard.split("/")
        codes = codes[int(_i)::int(_n)]
    if a.limit:
        codes = codes[: a.limit]
    import json
    _shard_tag = a.universe + "_" + a.shard.replace("/", "_")
    _prog_path = PROG.with_name(f"backfill_progress_{_shard_tag}.json") if a.shard != "0/1" else PROG
    prog = json.loads(_prog_path.read_text(encoding="utf-8")) if _prog_path.exists() else {}
    OUT.mkdir(parents=True, exist_ok=True)
    PROG.parent.mkdir(parents=True, exist_ok=True)
    print(f"股票池 {len(codes)} 只 | {start} ~ {end} | 输出 {OUT}", flush=True)
    ok = fail = skip = 0
    for n, code in enumerate(codes, 1):
        fp = OUT / f"{code.replace('.', '_')}.parquet"
        # ★ 2026-12-04 修：原判定只看文件体积（>2.5MB），而退市/长期停牌股即使拉满全区间也只有 0.3~2MB
        #   ⇒ 永远被重复拉取（每只 36 次 API），分批驱动下会原地打转（进度不增、白烧调用）。
        #   改为「进度表 done_end 已到 end 即跳过」；文件体积不再作为跳过条件
        #   （旧文件多数 >2.5MB，若保留体积兜底会永远跳过、无法补新日期）。
        _done = (prog.get(code) or {}).get("done_end")
        if _done and _done >= end:
            skip += 1
            continue
        try:
            import pandas as pd
            frames = []
            cur = start
            while cur <= end:
                y, mth = int(cur[:4]), int(cur[4:6])
                mm = mth + 1
                yy = y
                if mm > 12:
                    mm, yy = 1, y + 1
                # 段末 = cur + chunk_days
                d0 = datetime(int(cur[:4]), int(cur[4:6]), int(cur[6:]))
                d1 = d0.fromtimestamp(d0.timestamp() + a.chunk_days * 86400)
                seg_end = min(d1.strftime("%Y%m%d"), end)
                df = pro.stk_mins(ts_code=code, freq="1min",
                                  start_date=f"{cur[:4]}-{cur[4:6]}-{cur[6:]} 09:30:00",
                                  end_date=f"{seg_end[:4]}-{seg_end[4:6]}-{seg_end[6:]} 15:00:00")
                if df is not None and len(df):
                    frames.append(df)
                if seg_end >= end:
                    break
                cur = (datetime.strptime(seg_end, "%Y%m%d").fromtimestamp(
                    datetime.strptime(seg_end, "%Y%m%d").timestamp() + 86400)).strftime("%Y%m%d")
                time.sleep(0.05)
            if frames:
                newf = pd.concat(frames).drop_duplicates(subset=["trade_time"])
                # ★ 2026-12-09 修复：原实现只写本次拉取段，会覆盖掉该股票 2022–2026 全历史
                #   （docstring 写「增量追加」但代码没有读旧 parquet）。必须先读旧文件再合并。
                # 旧 parquet 的 trade_time 是字符串，Tushare 新返回可能是 Timestamp；统一成
                # "YYYY-MM-DD HH:MM:SS" 字符串再排序，避免 str/Timestamp 混排报错。
                newf["trade_time"] = pd.to_datetime(newf["trade_time"]).dt.strftime("%Y-%m-%d %H:%M:%S")
                if fp.exists():
                    oldf = pd.read_parquet(fp)
                    oldf["trade_time"] = pd.to_datetime(oldf["trade_time"]).dt.strftime("%Y-%m-%d %H:%M:%S")
                    allf = pd.concat([oldf, newf], ignore_index=True)
                    allf = allf.drop_duplicates(subset=["trade_time"]).sort_values("trade_time")
                else:
                    allf = newf.sort_values("trade_time")
                allf.to_parquet(fp, index=False)
                # ★ 2026-12-09 修复：不能用请求的 end 标记完成。Tushare 分钟数据在收盘后
                #   可能尚未发布当日；按实际最大 trade_time 记 done_end，未到 end 时下次会重试。
                _actual_end = str(allf["trade_time"].max())[:10].replace("-", "")
                prog[code] = {"done_end": _actual_end, "rows": int(len(allf))}
                ok += 1
            else:
                fail += 1
        except Exception as exc:  # noqa: BLE001
            fail += 1
            print(f"  [fail] {code}: {type(exc).__name__} {str(exc)[:60]}", flush=True)
        if n % 20 == 0:
            _prog_path.write_text(json.dumps(prog, ensure_ascii=False), encoding="utf-8")
            print(f"  {n}/{len(codes)} 完成（ok {ok} fail {fail} skip {skip}）", flush=True)
    _prog_path.write_text(json.dumps(prog, ensure_ascii=False), encoding="utf-8")
    print(f"[done] ok {ok} fail {fail} skip {skip}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
