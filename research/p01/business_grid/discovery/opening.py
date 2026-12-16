"""冻结前 30 分钟原价、量、区间及收盘前强度，仅用实际有成交且单位可核对的分钟。"""

from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
import json
import numpy as np
import pandas as pd
from datahub import minute_io
from ..peers import load_panel
from ..settings import START, END, require
from .common import ROOT, table, dump, digest, init

DIR = ROOT / "minutes"
SIZE = 40
BARS = ("open", "high", "low", "vwap", "vol")
INDICATORS = (
    "a1",
    "a5",
    "a15",
    "a30",
    "r5",
    "r15",
    "r30",
    "tail",
    "tail_share",
    "morning_share",
    "ratio",
    "auction",
)
IDS = {k: i for i, k in enumerate(INDICATORS)}


def stock(p, j, days, begin, stop):
    code = p.codes[j]
    n = stop - begin
    mat = np.full((n, 31, len(BARS)), np.nan, np.float32)
    info = np.full((len(INDICATORS), n), np.nan, np.float32)
    legal = (
        ~p.halted[begin:stop, j]
        & (p.open[begin:stop, j] > 0)
        & p.bounded[begin:stop, j]
    )
    summary = dict(
        code=code,
        j=j,
        expected=int(legal.sum()),
        seen=0,
        found=0,
        first=0,
        tail=0,
        raw=0,
        bad_price=0,
        mismatch=0,
        vol=0,
    )
    df = minute_io.load_bars(code, START, END)
    if df is None or not len(df):
        return mat, info, summary
    require(
        df.ts_code.eq(code).all() and not df.trade_time.duplicated().any(),
        "分钟串码或重复 " + code,
    )
    times = df.trade_time.to_numpy(dtype="datetime64[m]").astype("int64")
    day = times // 1440
    part = times % 1440
    pos = np.searchsorted(days, day)
    require((pos < n).all() and (days[pos] == day).all(), "非交易日分钟 " + code)
    summary["raw"] = len(df)
    total = np.bincount(pos, minlength=n)
    good = legal & (total >= 200)
    summary["seen"] = int(good.sum())
    z = df[["open", "high", "low", "close", "vol", "amount"]].to_numpy(np.float64)
    ini, hi, lo, close, vol, amount = z.T
    early = (part >= 570) & (part <= 600) & legal[pos]
    first = (part == 570) & legal[pos] & (vol > 0)
    summary["mismatch"] = int(
        np.sum(np.abs(ini[first] - p.open[begin + pos[first], j]) > 0.0051)
    )
    # 不因 09:30 档缺失或集合价不同而伪造连续竞价。每一分钟独立确定可成交量。
    active = early & (vol > 0) & (amount > 0) & (lo > 0) & (hi >= lo)
    px = np.divide(amount, vol, out=np.zeros_like(amount), where=vol > 0)
    valid = (
        active
        & (px >= lo - 0.0101)
        & (px <= hi + 0.0101)
        & (ini <= hi + 0.0051)
        & (ini >= lo - 0.0051)
    )
    valid &= (hi <= p.ceiling[begin + pos, j] + 0.0051) & (
        lo >= p.floor[begin + pos, j] - 0.0051
    )
    summary["bad_price"] = int((active & ~valid).sum())
    summary["vol"] = int(valid.sum())
    idx = pos[valid]
    segment = part[valid] - 570
    mat[idx, segment] = np.column_stack(
        [
            np.round(ini[valid], 2),
            np.round(hi[valid], 2),
            np.round(lo[valid], 2),
            np.clip(px[valid], lo[valid], hi[valid]),
            vol[valid],
        ]
    )
    summary["first"] = int(np.isfinite(mat[:, 1, 4]).sum())
    summary["found"] = int(np.isfinite(mat[:, 1:, 4]).any(axis=1).sum())
    auction = mat[:, 0, 3] * mat[:, 0, 4]
    info[IDS["auction"]] = auction / 1.0e6
    for m in (1, 5, 15, 30):
        series = mat[:, 1 : m + 1, 3] * mat[:, 1 : m + 1, 4]
        actual = np.nansum(series, axis=1)
        info[IDS["a" + str(m)]] = np.where(actual > 0, actual / 1.0e6, np.nan)
        if m != 1:
            mask = (part == 570 + m) & legal[pos]
            i = pos[mask]
            info[IDS["r" + str(m)], i] = 100 * (close[mask] / p.open[begin + i, j] - 1)
    eod = (part >= 871) & (part <= 900)
    last = np.full((n, 30), np.nan)
    last[pos[eod], part[eod] - 871] = close[eod]
    known = good & np.all(np.isfinite(last) & (last > 0), axis=1)
    summary["tail"] = int(known.sum())
    info[IDS["tail"], known] = (last[known, -1] / last[known, 0] - 1) * 100
    late_sum = np.bincount(pos[eod], weights=amount[eod], minlength=n)
    reference = p.amount[begin:stop, j] * 1000
    info[IDS["tail_share"], known] = late_sum[known] / reference[known]
    info[IDS["morning_share"], good] = info[IDS["a30"], good] * 1.0e6 / reference[good]
    total_sum = np.bincount(pos, weights=np.nan_to_num(amount), minlength=n)
    info[IDS["ratio"], good] = total_sum[good] / reference[good]
    return mat, info, summary


def main():
    init()
    DIR.mkdir(exist_ok=True)
    p, _ = load_panel()
    start = perf_counter()
    begin = p.pos[START]
    stop = p.pos[END] + 1
    cal = (
        pd.to_datetime(p.days[begin:stop])
        .to_numpy(dtype="datetime64[D]")
        .astype("int64")
    )
    records = []
    file = []
    stats = np.full((len(INDICATORS), stop, len(p.codes)), np.nan, np.float32)
    with ThreadPoolExecutor(max_workers=3) as pool:
        for lo in range(0, len(p.codes), SIZE):
            hi = min(len(p.codes), lo + SIZE)
            path = DIR / f"block_{lo:04}.npy"
            meta = path.with_suffix(".json")
            cache = path.with_suffix(".features.npy")
            if path.exists() and meta.exists() and cache.exists():
                details = json.loads(meta.read_bytes())
                require(
                    details["sha256"] == digest(path)
                    and details["features"] == digest(cache),
                    "分钟分片异常",
                )
                stats[:, begin:stop, lo:hi] = np.load(cache)
            else:
                buffer = np.empty((hi - lo, stop - begin, 31, len(BARS)), np.float32)
                log = []
                for idx, (v, f, r) in enumerate(
                    pool.map(lambda j: stock(p, j, cal, begin, stop), range(lo, hi))
                ):
                    buffer[idx] = v
                    stats[:, begin:stop, lo + idx] = f
                    log.append(r)
                np.save(path, buffer)
                np.save(cache, stats[:, begin:stop, lo:hi])
                details = dict(
                    lo=lo, hi=hi, sha256=digest(path), features=digest(cache), rows=log
                )
                dump(meta, details)
                del buffer
            records.extend(details["rows"])
            file.append({k: v for k, v in details.items() if k != "rows"})
            if lo % 200 == 0:
                print(hi, len(p.codes), round(perf_counter() - start, 1), flush=True)
    cols = pd.DataFrame(records)
    require(np.array_equal(cols.code, p.codes), "分钟股票顺序错误")
    table(DIR / "coverage.csv", cols)
    table(DIR / "parts.csv", pd.DataFrame(file))
    np.save(DIR / "indicators.npy", stats)
    result = cols.sum(numeric_only=True).drop("j").to_dict()
    result.update(
        days=len(cal), codes=len(p.codes), sha256=digest(DIR / "indicators.npy")
    )
    dump(DIR / "summary.json", result)
    print(result, flush=True)


if __name__ == "__main__":
    main()
