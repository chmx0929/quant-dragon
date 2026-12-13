"""从原价、因子、历史名称和开盘边界重建核心角色研究底表。仅供固定历史区间。

原价判断开盘成交和价格边界。跨日比较使用原价乘当期因子。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import pickle
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from config import v7
from engine import v7_limits, v7_universe

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
OUT = ROOT / "artifacts/subjective/roles_20261213"
RAW_AUX = DATA / "subjective_inputs"
FIRST, START, END = "20201208", "20220104", "20261211"
WARM = DATA / "backtest/v7_prehistory_20220104"
RAW = DATA / f"backtest/cache/marketx_raw_{START}_{END}.pkl"
QFQ = DATA / f"backtest/cache/marketx_{START}_{END}.pkl"
EXTRA = DATA / "theme_intraday/limits"
FIELDS = ("open", "high", "low", "close", "pre_close", "amount", "pct_chg", "circ_mv")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class Sources:
    """大文件逐个读取。成批日线和价格边界以文件名及内容哈希汇总。"""

    def __init__(self):
        self.hashes = {}

    def read(self, path):
        group = self.hashes.setdefault(path.parent.relative_to(ROOT).as_posix(), {})
        group[path.name] = digest(path)
        with path.open("rb") as f:
            return json.load(f) if path.suffix == ".json" else pickle.load(f)

    def report(self):
        return {
            folder: records
            if len(records) < 20
            else {
                "files": len(records),
                "sha256_sorted_name_hash_pairs": hashlib.sha256(
                    json.dumps(sorted(records.items()), separators=(",", ":")).encode()
                ).hexdigest(),
            }
            for folder, records in self.hashes.items()
        }


def universe(master, days):
    """代码列含历史退市股。主板资格精确至上市、生效名称、退市日，无额外上市天数门槛。"""
    codes = sorted(
        c
        for c, (board, listed, retired) in master["stocks"].items()
        if board == "主板"
        and listed
        and listed <= days[-1]
        and (not retired or retired > days[0])
        and not v7.is_excluded_code(c)
    )
    valid = np.array(
        [[v7_universe.eligible(master, c, d) for c in codes] for d in days], dtype=bool
    )
    return codes, valid


def prices(sources, days, codes, n_warm):
    col = {c: j for j, c in enumerate(codes)}
    shape = len(days), len(codes)
    arrays = {field: np.full(shape, np.nan) for field in (*FIELDS, "factor")}
    for i, day in enumerate(days[:n_warm]):
        frame = sources.read(WARM / "raw" / f"{day}.pkl").reindex(codes)
        for field in FIELDS:
            arrays[field][i] = frame[field].to_numpy(dtype=float)
        arrays["factor"][i] = frame["adj_factor"].to_numpy(dtype=float)
    raw = sources.read(RAW)
    if sorted(raw) != days[n_warm:] or not all(raw.values()):
        raise ValueError("原始行情交易日与上证日历不一致")
    for i, d in enumerate(days[n_warm:], n_warm):
        for c, row in raw.pop(d).items():
            j = col.get(c)
            if j is not None:
                for field in FIELDS:
                    arrays[field][i, j] = row.get(field)
    del raw
    factors = sources.read(DATA / "adj/adj_factor.pkl")
    for i, d in enumerate(days[n_warm:], n_warm):
        if not factors.get(d):
            raise ValueError(f"{d} 整日缺少复权因子")
        arrays["factor"][i] = [factors[d].get(c) for c in codes]
    for field, value in arrays.items():
        value[~np.isfinite(value)] = np.nan
        if field not in ("pct_chg", "amount"):
            value[value <= 0] = np.nan
    return arrays


def calendar(sources):
    prefix = sorted(d for d in sources.read(WARM / "index.pkl") if FIRST <= d < START)
    active = sorted(
        d for d in sources.read(DATA / "index/sse_daily.pkl") if START <= d <= END
    )
    if (len(prefix), len(active)) != (261, 1197) or (
        prefix[0],
        active[0],
        active[-1],
    ) != (FIRST, START, END):
        raise ValueError("缺少预热日或正式交易日")
    return prefix + active, len(prefix)


def download_bounds(pro, code, days):
    """只发送股票代码、研究窗口和需要的字段。拒绝异股、跨期、重复、截断响应。"""
    frame = pro.stk_limit(
        ts_code=code,
        start_date=START,
        end_date=END,
        limit=5000,
        fields="trade_date,ts_code,up_limit,down_limit",
    )
    if frame is None or len(frame) >= 5000:
        raise RuntimeError(f"{code} 官方价格边界响应不完整")
    rows = {}
    for row in frame.itertuples():
        d = str(row.trade_date)
        if row.ts_code != code or d not in days or d in rows:
            raise ValueError(f"{code} {d} 价格边界证券或日期不符")
        upper, lower = float(row.up_limit), float(row.down_limit)
        if 0 < lower < upper and np.isfinite(upper):
            rows[d] = [upper, lower]
    return rows


def price_bands(sources, days, codes, opening_prices, fetch=False):
    """按日和证券归并官方原价边界。默认离线，显式补数只写本地研究目录。"""
    pos = {d: i for i, d in enumerate(days) if d >= START}
    col = {c: j for j, c in enumerate(codes)}
    matrix = np.full((len(days), len(codes), 2), np.nan)
    sources_used = {}

    def put(i, j, quote):
        if (
            len(quote) != 2
            or not 0 < quote[1] < quote[0]
            or not math.isfinite(quote[0])
        ):
            raise ValueError(f"价格边界异常 {codes[j]} {days[i]}")
        if np.isfinite(matrix[i, j, 0]):
            if tuple(matrix[i, j]) != tuple(quote):
                raise ValueError(f"官方限价冲突 {codes[j]} {days[i]}")
            return
        matrix[i, j] = quote

    for folder in (v7_limits.CACHE, EXTRA, RAW_AUX / "limits"):
        before = int(np.isfinite(matrix[:, :, 0]).sum())
        for path in sorted(
            folder.glob(
                "*_????????_????????.pkl"
                if folder in (v7_limits.CACHE, EXTRA)
                else "??????.??.json"
            )
        ):
            code = path.stem.split("_")[0]
            if code not in col:
                continue
            for d, quote in sources.read(path).items():
                if d in pos:
                    put(pos[d], col[code], quote)
        for path in sorted(folder.glob("limits_????????.pkl")):
            day = path.stem[-8:]
            if day in pos:
                for c, quote in sources.read(path).items():
                    if c in col:
                        put(pos[day], col[c], quote)
        sources_used[folder.relative_to(ROOT).as_posix()] = (
            int(np.isfinite(matrix[:, :, 0]).sum()) - before
        )
    if fetch:
        need = (
            np.isfinite(opening_prices)
            & ~np.isfinite(matrix[:, :, 0])
            & (np.asarray(days)[:, None] >= START)
        )
        pending = [codes[j] for j in np.where(need.any(axis=0))[0]]
        print("需要补采官方价格边界的证券数", len(pending), flush=True)
        if pending:
            from datahub.rate_limit import get_pro

            pro = get_pro()
            folder = RAW_AUX / "limits"
            folder.mkdir(parents=True, exist_ok=True)

            def fetch_one(c):
                return c, download_bounds(pro, c, pos)

            before = int(np.isfinite(matrix[:, :, 0]).sum())
            with ThreadPoolExecutor(max_workers=4) as workers:
                for count, (c, quotes) in enumerate(workers.map(fetch_one, pending), 1):
                    j = col[c]
                    path = folder / f"{c}.json"
                    existing = sources.read(path) if path.is_file() else {}
                    for d, quote in quotes.items():
                        if np.isfinite(matrix[pos[d], j, 0]) or need[pos[d], j]:
                            put(pos[d], j, quote)
                        if need[pos[d], j]:
                            existing[d] = quote
                    if existing:
                        tmp = path.with_suffix(".tmp")
                        tmp.write_text(
                            json.dumps(existing, sort_keys=True, allow_nan=False),
                            encoding="utf8",
                        )
                        tmp.replace(path)
                        sources.read(path)
                    if count % 50 == 0:
                        print("已核对", count, "/", len(pending), flush=True)
            sources_used[folder.relative_to(ROOT).as_posix()] += (
                int(np.isfinite(matrix[:, :, 0]).sum()) - before
            )
    return matrix[:, :, 0], matrix[:, :, 1], sources_used


def suspension_flags(sources, days, codes, at="09:30"):
    files = sorted(v7_limits.CACHE.glob(f"suspensions_{START}_????????.pkl"))
    if not files:
        raise ValueError("缺少停牌缓存")
    stops = sources.read(files[-1])
    for day in days:
        if day > files[-1].stem[-8:]:
            stops.update(sources.read(EXTRA / f"stops_{day}.pkl"))
    pos = {d: i for i, d in enumerate(days)}
    col = {c: j for j, c in enumerate(codes)}
    result = np.zeros((len(days), len(codes)), dtype=bool)
    for (d, c), periods in stops.items():
        if c in col and d in pos and v7_limits.halted_at(periods, at):
            result[pos[d], col[c]] = True
    return result


def no_regular_limit(upper, lower):
    """本批原始数据的两种异常高上限配 0.01 元下限。不将所有非整分报价一概拒绝。"""
    return ((upper == 99999.999) | (upper == 999999.999)) & (lower == 0.01)


def opening(px, factor, valid, halted, upper, lower):
    """只看开盘时点的资格、停牌、原始开盘价及上下限，因子缺失不能估算跨日收益。"""
    bounded = np.isfinite(upper) & np.isfinite(lower) & (lower > 0) & (upper > lower)
    bounded &= ~no_regular_limit(upper, lower)
    ok = bounded & ~halted & np.isfinite(factor) & (factor > 0) & np.isfinite(px)
    ok &= (px >= lower - 1e-8) & (px <= upper + 1e-8)
    return dict(
        bounded=bounded,
        buy=ok & valid & (px < upper - 1e-8),
        sell=ok & (px > lower + 1e-8),
    )


def ex_date_check(a):
    """原始前收与前一日报价按因子折算后的前收交叉比较。成交价仍用原价。"""
    f = a["factor"]
    implied = a["close"][:-1] * f[:-1] / f[1:]
    delta = np.abs(implied - a["pre_close"][1:])
    changed = np.isfinite(delta) & (f[:-1] != f[1:])
    return dict(
        factor_changes=int(changed.sum()),
        over_one_cent=int((changed & (delta > 0.010001)).sum()),
        max_yuan=float(delta[changed].max(initial=0)),
    )


def qfq_check(sources, a, days, codes, n_warm):
    """独立前复权缓存仅校验，锚不进入交易矩阵。对每个股票核对同一尺度下所有交易日。"""
    qfq = sources.read(QFQ)
    if sorted(qfq) != days[n_warm:]:
        raise ValueError("校验用前复权行情与原始行情日历不符")
    col = {c: j for j, c in enumerate(codes)}
    expected = {k: a[k] * a["factor"] for k in ("open", "high", "close")}
    anchor = np.full(len(codes), np.nan)
    count, worst = 0, 0.0
    for i, day in enumerate(days[n_warm:], n_warm):
        rows = qfq.pop(day)
        for field in expected:
            row = np.full(len(codes), np.nan)
            for c, quote in rows.items():
                if c in col:
                    row[col[c]] = quote.get(field)
            ref = expected[field][i]
            ok = np.isfinite(ref)
            if not np.all(np.isfinite(row[ok]) & (row[ok] > 0)):
                raise ValueError(f"{day} 前复权检查缺少 {field}")
            init = ok & np.isnan(anchor)
            anchor[init] = ref[init] / row[init]
            error = np.abs(row[ok] * anchor[ok] / ref[ok] - 1)
            worst = max(worst, float(error.max(initial=0)))
            count += len(error)
    if worst > 1e-7:
        raise ValueError(f"原价与前复权比例不一致 {worst}")
    return dict(observations=count, max_relative_error=worst)


def coverage(a, n, halted, upper, lower):
    """分别统计无官方记录、无法确认常规限制的哨兵和真实越界。"""
    quoted = np.isfinite(a["open"])
    quotes = quoted[n:]
    valid = a["valid"][n:]
    missing = quotes & ~a["bounded"][n:]
    abnormal = no_regular_limit(upper[n:], lower[n:])
    non_cent = (np.abs(100 * upper[n:] - np.rint(100 * upper[n:])) > 1e-7) | (
        np.abs(100 * lower[n:] - np.rint(100 * lower[n:])) > 1e-7
    )
    return dict(
        open_quotes=int(quotes.sum()),
        eligible_open_quotes=int((quotes & valid).sum()),
        missing_factor=int((quoted & ~np.isfinite(a["factor"])).sum()),
        missing_or_unrestricted_bounds=int(missing.sum()),
        eligible_missing_or_unrestricted_bounds=int((missing & valid).sum()),
        missing_official_bounds=int((missing & ~abnormal).sum()),
        no_regular_limit=int((quotes & abnormal).sum()),
        non_cent_limits=int((quotes & non_cent).sum()),
        missing_bound_codes=[
            str(c)
            for j, c in enumerate(a["codes"])
            if (missing[:, j] & ~abnormal[:, j]).any()
        ],
        outside_bounds=int(
            (a["bounded"] & ((a["open"] > upper) | (a["open"] < lower))).sum()
        ),
        halted_at_open=int(halted.sum()),
        buy_stock_days=int(a["buy"].sum()),
        sell_stock_days=int(a["sell"].sum()),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch-limits",
        action="store_true",
        help="显式向 stk_limit 补齐缺失的开盘价格边界",
    )
    args = parser.parse_args()
    if not v7.research_allowed(END, "tuning")[0]:
        raise ValueError("禁止使用封存时期数据")
    sources = Sources()
    days, n = calendar(sources)
    master = sources.read(v7_universe.CACHE)
    if master["through"] < END:
        raise ValueError("资格主表未覆盖研究期")
    codes, valid = universe(master, days)
    print("行情范围", days[0], days[-1], len(days), len(codes), flush=True)
    a = prices(sources, days, codes, n)
    a["valid"] = valid
    starts = np.array([master["stocks"][c][1] for c in codes])
    ends = np.array([master["stocks"][c][2] or "99999999" for c in codes])
    a["delisted"] = np.asarray(days)[:, None] >= ends
    a["listed"] = np.searchsorted(days, starts)
    a["seasoned"] = np.arange(len(days))[:, None] >= a["listed"] + 60
    if not np.array_equal(np.isfinite(a["close"]), np.isfinite(a["open"])):
        raise ValueError("日线只有开盘或收盘，须核查")
    if (np.isfinite(a["close"]) & ~np.isfinite(a["factor"])).any():
        raise ValueError("有价无因子")
    for field in ("high", "low", "amount", "pre_close"):
        if not np.all(a[field][np.isfinite(a["close"])] > 0):
            raise ValueError(f"有报价但 {field} 缺失或非正，先核对来源")
    print("原始日线及因子已载入", flush=True)
    upper, lower, usage = price_bands(
        sources, days, codes, a["open"], args.fetch_limits
    )
    halted = suspension_flags(sources, days, codes)
    a.update(ceiling=upper, floor=lower, halted=halted)
    a.update(opening(a["open"], a["factor"], valid, halted, upper, lower))
    print("已核对停牌和限价", usage, flush=True)
    checks = dict(ex_date=ex_date_check(a), qfq=qfq_check(sources, a, days, codes, n))
    for col in ("open", "close", "low", "high"):
        if np.any((a[col] > a["high"] + 1e-6) | (a[col] < a["low"] - 1e-6)):
            raise ValueError(f"{col} 原价不在高低点范围")
    quality = coverage(dict(a, codes=codes), n, halted, upper, lower)
    if quality["missing_official_bounds"] or quality["outside_bounds"]:
        raise ValueError("原始开盘价缺少官方限价或越界，不能继续生成底表")
    OUT.mkdir(parents=True, exist_ok=True)
    dest = OUT / "prices.npz"
    tmp = OUT / "prices.tmp.npz"
    np.savez(tmp, days=days, codes=codes, **a)
    result = dict(
        warmup=[FIRST, days[n - 1]],
        start=START,
        end=END,
        warmup_days=n,
        sessions=len(days) - n,
        stocks=len(codes),
        master_through=master["through"],
        checks=checks,
        coverage=quality,
        bounds_by_source=usage,
        sources=sources.report(),
        npz_sha256=digest(tmp),
        note="价格为未复权元，amount 为千元，pct_chg 为百分点。跨日用原价乘当日因子。"
        "预热日仅算指标，无成交。开盘缺报价、因子、有效限价或停牌均不成交。"
        "上限 99999.999 或 999999.999 元且下限 0.01 元视为无法确认常规限价，不模拟这类开盘。"
        "有效主板非ST资格约束买入。卖出不因转为ST而受阻。补充边界文件仅含原始上下限。",
    )
    meta = OUT / "prices.tmp.json"
    meta.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False),
        encoding="utf8",
    )
    if dest.exists() and digest(dest) == result["npz_sha256"]:
        tmp.unlink()
    else:
        tmp.replace(dest)
    meta.replace(OUT / "prices.json")
    print(checks, {k: v for k, v in quality.items() if type(v) is int}, flush=True)


if __name__ == "__main__":
    main()
