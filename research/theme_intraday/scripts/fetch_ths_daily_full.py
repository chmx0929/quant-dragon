"""显式运行时增量获取同花顺指数。接口失败或截断时不清空已保存的历史。"""

import argparse
import datetime
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from datahub.pickle_io import write_pickle
from research.theme_intraday.scripts.build_core_history_full import DATA, load


def merge_series(old, dates, closes, name):
    prices = dict(zip(old.get("dates", []), old.get("close", []), strict=True))
    prices.update(
        {str(day): float(close) for day, close in zip(dates, closes, strict=True) if close > 0}
    )
    days = sorted(prices)
    return {"dates": days, "close": [prices[d] for d in days], "name": name}


def main():
    from datahub.rate_limit import get_pro

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--end", default=datetime.datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
    )
    parser.add_argument(
        "--strict", action="store_true", help="部分指数无权限时报失败；默认部分成功视为成功"
    )
    args = parser.parse_args()
    datetime.datetime.strptime(args.end, "%Y%m%d")
    path = DATA / "ths/ths_daily_full.pkl"
    out = load(path) if path.exists() else {}
    catalog = {x["ts_code"]: x["name"] for x in load("ths/ths_index.pkl") if x.get("ts_code")}
    pro = get_pro()
    updated = errors = 0
    for code, name in catalog.items():
        old = out.get(code, {})
        start = max(old.get("dates", []), default="20200101")
        if start > args.end:
            continue
        try:
            frame = pro.ths_daily(ts_code=code, start_date=start, end_date=args.end)
            if frame is None or frame.empty:
                continue
            out[code] = merge_series(old, frame["trade_date"], frame["close"], name)
            updated += 1
        except Exception as exc:
            errors += 1
            print("ERR", code, type(exc).__name__, flush=True)
    if not updated:
        raise RuntimeError("没有返回有效指数数据，原缓存保持不变")
    write_pickle(path, out)
    if errors:
        print(f"WARN {errors} 个指数拉取失败（多为无权限/已失效），已保留其余更新")
    print("updated", updated, "total", len(out), "errors", errors)
    # 默认部分成功即成功；调度任务不应因少量无权限指数被标成失败。
    return int(bool(args.strict and errors))


if __name__ == "__main__":
    raise SystemExit(main())
