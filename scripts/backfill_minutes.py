# -*- coding: utf-8 -*-
"""按股票分片、分时段请求分钟数据。默认股票池为主板非 ST，all 覆盖全市场。
新旧记录按时间合并，重复记录以本次数据为准。校验后原子替换，按实际返回日期记录进度。
若历史文件损坏则保留原件并报告错误，不能以单日增量替换整份历史。

用法：
  python scripts/backfill_minutes.py --years 1          # 最近 1 年
  python scripts/backfill_minutes.py --start 20240101 --end 20261203
  python scripts/backfill_minutes.py --limit 50         # 只跑前 50 只（试跑）
"""

from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from datetime import datetime, timedelta
import json
from pathlib import Path
import pickle
import sys
import tempfile
import time

from filelock import FileLock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data/minute/by_stock"
PROG = ROOT / "data/minute/backfill_progress.json"
DAILY = ROOT / "data/backtest/cache/marketx_live.pkl"
# 本地源含 09:30 集合竞价，午后从 13:01 开始。
TICKS = {f"{m // 60:02}:{m % 60:02}:00" for m in (*range(570, 691), *range(781, 901))}


def write_json(path, data):
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        tmp = Path(folder) / path.name
        tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
        tmp.replace(path)


def sessions():
    """按日线版本构建逐股交易日索引，进程共享，避免多个分片同时装入完整日线。"""
    cache = PROG.with_name("_market_sessions.json")
    cache.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(cache) + ".lock", timeout=180):
        stat = DAILY.stat()
        version = [stat.st_mtime_ns, stat.st_size]
        if cache.is_file():
            saved = json.loads(cache.read_text(encoding="utf-8"))
            if saved["source"] == version:
                return saved["days"], saved["active"]
        with DAILY.open("rb") as fh:
            market = pickle.load(fh)
        days = sorted(market)
        # 每只股票每天一个字符，有日线记 1。全市场五年约 7 MB。
        bitmap = {}
        for i, day in enumerate(days):
            for code in market[day]:
                if code not in bitmap:
                    bitmap[code] = bytearray(b"0" * len(days))
                bitmap[code][i] = ord("1")
        active = {code: bits.decode("ascii") for code, bits in bitmap.items()}
        write_json(PROG.with_name("_universe_all.json"), sorted(active))
        write_json(cache, {"source": version, "days": days, "active": active})
        return days, active


def universe(days, active):
    from engine.v7_universe import eligible, load_master

    master = load_master(days[-1])
    return sorted(c for c, bits in active.items() if bits[-1] == "1" and eligible(master, c, days[-1]))


def day_mask(day):
    """每年 12×31 位，按月日定位，不把首末日之间的空洞视为已完成。"""
    return 1 << ((int(day[4:6]) - 1) * 31 + int(day[6:]) - 1)


def completed(record, day):
    return bool(int(record.get("verified", {}).get(day[:4], "0"), 16) & day_mask(day))


def covered_codes(day, target):
    """单日补数跨分片去重，新增上市股票造成分片位移也不重复下载。"""
    done = set()
    for path in PROG.parent.glob("backfill_progress_all_*.json"):
        try:
            records = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"[minutes] WARN: 进度不可读 {path.name} {exc}", flush=True)
            continue
        for code in (records.keys() & target) - done:
            fp = OUT / f"{code.replace('.', '_')}.parquet"
            if completed(records[code], day) and fp.is_file():
                done.add(code)
    return done


def mark_days(record, days, rows):
    checked = dict(record.get("verified", {}))
    for day in days:
        checked[day[:4]] = format(int(checked.get(day[:4], "0"), 16) | day_mask(day), "x")
    return {
        "rows": rows,
        "verified": checked,
        "done_start": min(record.get("done_start", "99999999"), min(days)),
        "done_end": max(record.get("done_end", ""), max(days)),
    }


def complete_days(frame, code, expected):
    """保留完整且有效的交易日。空段、缺尾盘、重复分钟与其他证券均不能刷进度。"""
    import numpy as np
    import pandas as pd

    if frame is None or frame.empty:
        return set()
    if set(frame["ts_code"]) != {code}:
        raise ValueError("返回的证券代码与请求不符")
    stamps = pd.to_datetime(frame["trade_time"])
    date = stamps.dt.strftime("%Y%m%d")
    tick = stamps.dt.strftime("%H:%M:%S")
    prices = frame[["open", "high", "low", "close"]].to_numpy(dtype=float)
    amount = frame["amount"].to_numpy(dtype=float)
    valid = tick.isin(TICKS) & ~stamps.duplicated() & np.isfinite(prices).all(axis=1)
    valid &= (prices > 0).all(axis=1) & np.isfinite(amount) & (amount >= 0)
    good = valid.groupby(date).agg(["size", "all"])
    return {d for d in expected if d in good.index and good.at[d, "size"] == len(TICKS) and good.at[d, "all"]}


def legacy_days(fp, code, wanted):
    """旧版 done_end 没有逐日证据。仅首次迁移时读取旧文件实际分钟，避免盲目重拉。"""
    import pandas as pd
    import pyarrow as pa
    import pyarrow.parquet as pq

    lower = pd.Timestamp(min(wanted))
    upper = pd.Timestamp(max(wanted)) + pd.Timedelta(days=1)
    if not pa.types.is_timestamp(pq.read_schema(fp).field("trade_time").type):
        lower, upper = str(lower), str(upper)
    frame = pd.read_parquet(fp, filters=[("trade_time", ">=", lower), ("trade_time", "<", upper)])
    return complete_days(frame, code, wanted)


def merge_minutes(fp, newf):
    """保护已有历史，避免中断留下截断的 parquet 或两次同股更新互相覆盖。"""
    import pandas as pd
    import pyarrow.parquet as pq

    with FileLock(str(fp) + ".lock", timeout=60):
        newf = newf.copy()
        newf["trade_time"] = pd.to_datetime(newf["trade_time"]).dt.strftime("%Y-%m-%d %H:%M:%S")
        if fp.exists():
            old = pd.read_parquet(fp)
            old["trade_time"] = pd.to_datetime(old["trade_time"]).dt.strftime("%Y-%m-%d %H:%M:%S")
            newf = pd.concat([old, newf], ignore_index=True)
        merged = newf.drop_duplicates("trade_time", keep="last").sort_values("trade_time")
        with tempfile.TemporaryDirectory(dir=fp.parent) as folder:
            temp = Path(folder) / fp.name
            merged.to_parquet(temp, index=False)
            if pq.read_metadata(temp).num_rows != len(merged):
                raise ValueError(f"{fp.name} 行数不符")
            temp.replace(fp)
        return merged


def fetch_days(pro, code, wanted, chunk_days):
    """只请求缺失区间。服务若返回部分数据，只写入其中已完整的交易日。"""
    import pandas as pd

    if chunk_days < 1:
        raise ValueError("chunk_days 必须为正")
    frames, done = [], set()
    pending = sorted(wanted)
    while pending:
        first = datetime.strptime(pending[0], "%Y%m%d")
        cut = bisect_right(pending, (first + timedelta(days=chunk_days - 1)).strftime("%Y%m%d"))
        batch, pending = pending[:cut], pending[cut:]
        last = datetime.strptime(batch[-1], "%Y%m%d")
        frame = pro.stk_mins(
            ts_code=code,
            freq="1min",
            start_date=f"{first:%Y-%m-%d} 09:30:00",
            end_date=f"{last:%Y-%m-%d} 15:00:00",
        )
        good = complete_days(frame, code, batch)
        if good:
            done.update(good)
            frames.append(frame[pd.to_datetime(frame["trade_time"]).dt.strftime("%Y%m%d").isin(good)])
        if pending:
            time.sleep(0.05)
    return done, pd.concat(frames, ignore_index=True) if frames else None


def process(codes, days, active, start, end, prog_path, max_stocks, chunk_days, connect):
    """按真实交易日断点续跑，失败分片返回非零，供每日增量任务重试。"""
    from pyarrow.parquet import read_metadata

    left, right = bisect_left(days, start), bisect_right(days, end)
    OUT.mkdir(parents=True, exist_ok=True)
    pro = None
    ok = fail = skip = 0
    if start == end and prog_path.name.startswith("backfill_progress_all_"):
        known = covered_codes(start, set(codes))
        codes = [code for code in codes if code not in known]
        skip = len(known)
    # 同分片的两个补数任务不可互相覆盖进度；不同分片共用原有的逐文件锁。
    with FileLock(str(prog_path) + ".lock", timeout=60):
        source = prog_path
        # 旧版未分片的 all 和 pool 共用一个进度文件。迁移后分别写入，原进度保留。
        if not source.exists() and source.name == "backfill_progress_all_0_1.json":
            source = PROG
        progress = json.loads(source.read_text(encoding="utf-8")) if source.exists() else {}

        def failures(code):
            item = progress.get(code, {})
            return item.get("failures", 0) if item.get("retry_range") == [start, end] else 0

        # --max-stocks 分批调用时先处理未尝试的证券，避免空响应卡住整个分片。
        for code in sorted(codes, key=failures):
            if max_stocks and ok + fail >= max_stocks:
                break
            fp = OUT / f"{code.replace('.', '_')}.parquet"
            record = progress.get(code, {}) if fp.is_file() else {}
            wanted = {
                days[i]
                for i in range(left, right)
                if active[code][i] == "1" and not completed(record, days[i])
            }
            if not wanted:
                skip += 1
                continue
            try:
                if "verified" not in record and record.get("done_end", "") >= min(wanted):
                    verified = legacy_days(fp, code, wanted)
                    if verified:
                        record = mark_days({}, verified, read_metadata(fp).num_rows)
                        progress[code] = record
                        wanted -= verified
                if not wanted:
                    skip += 1
                    continue
                if pro is None:
                    pro = connect()
                done, frame = fetch_days(pro, code, wanted, chunk_days)
                if done:
                    merged = merge_minutes(fp, frame)
                    progress[code] = mark_days(record if "verified" in record else {}, done, len(merged))
                if wanted - done:
                    raise ValueError(f"{len(wanted - done)} 个交易日分钟不全，首日 {min(wanted - done)}")
                ok += 1
            except Exception as exc:
                fail += 1
                progress[code] = {
                    **progress.get(code, {}),
                    "failures": failures(code) + 1,
                    "retry_range": [start, end],
                }
                print(f"  [fail] {code}: {type(exc).__name__} {str(exc)[:100]}", flush=True)
            if (ok + fail) % 20 == 0:
                write_json(prog_path, progress)
                print(f"  完成 ok {ok} fail {fail} skip {skip}", flush=True)
        write_json(prog_path, progress)
    print(f"[done] ok {ok} fail {fail} skip {skip}", flush=True)
    return int(fail > 0)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="")
    ap.add_argument("--end", default="")
    ap.add_argument("--years", type=float, default=1.0)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument(
        "--max-stocks", type=int, default=0, help="本次最多处理 N 只（0=不限；用于分批重启避免句柄耗尽）"
    )
    ap.add_argument(
        "--universe",
        default="pool",
        choices=("pool", "all"),
        help="pool=主板非ST池；all=全市场（历史并集，与日线对齐）",
    )
    ap.add_argument("--chunk-days", type=int, default=33)
    ap.add_argument("--shard", default="0/1", help="分片：i/N，例如 0/6")
    a = ap.parse_args()
    if a.chunk_days < 1 or a.years <= 0 or a.limit < 0 or a.max_stocks < 0:
        ap.error("分段天数和回溯年数须为正，股票数量不能为负")
    try:
        i, n = map(int, a.shard.split("/"))
        if not 0 <= i < n:
            raise ValueError
    except ValueError:
        ap.error("分片须为 i/N，且 0 <= i < N")
    days, active = sessions()
    end = a.end or days[-1]
    try:
        parsed = datetime.strptime(end, "%Y%m%d")
        start = a.start or (parsed - timedelta(days=round(a.years * 365.25))).strftime("%Y%m%d")
        datetime.strptime(start, "%Y%m%d")
        if len(start) != 8 or len(end) != 8 or start > end:
            raise ValueError
    except ValueError:
        ap.error("起止日须为 YYYYMMDD，且起日不能晚于止日")
    if start < days[0] or end > days[-1]:
        print(f"[WARN] 只处理日线缓存覆盖的交易日 {days[0]}~{days[-1]}", flush=True)
    codes = sorted(active) if a.universe == "all" else universe(days, active)
    codes = codes[i::n][: a.limit or None]
    prog_path = (
        PROG
        if a.universe == "pool" and n == 1
        else PROG.with_name(f"backfill_progress_{a.universe}_{i}_{n}.json")
    )
    print(f"股票池 {len(codes)} 只 | {start} ~ {end} | 输出 {OUT}", flush=True)
    from scripts.backtest_ab_tx import _pro

    return process(codes, days, active, start, end, prog_path, a.max_stocks, a.chunk_days, _pro)


if __name__ == "__main__":
    raise SystemExit(main())
