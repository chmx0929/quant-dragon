"""UP A / B 公开标题观察股。发布后下一交易日开盘观察，再下一交易日开盘退出。
胜率按可评估视频统计，组合按实际入场日合并、同股去重。默认写本地 JSON，--dry-run 仅核对。"""

import argparse
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import re
from statistics import mean, median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from config.fees import round_trip_pct
from engine.v7_universe import eligible, stock_name
from scripts.blogger_common import ROOT, full_code, load_pickle, valid_price

K = ROOT / "artifacts/bili_contest"
AUTHORS = {"A": "3706966528494365", "B": "95391373"}


def backtest(meta, market, master):
    days = sorted(market)
    if days[-1] > master["through"]:
        raise ValueError("证券主表未覆盖行情末日")
    # 同一交易日跨视频同一股票只占一个等权仓位。
    by_day = defaultdict(dict)
    rows = []
    events = mentions = 0
    for video in meta:
        title = video.get("title") or ""
        if video.get("charging") or "【观察】" not in title:
            continue
        events += 1
        day = datetime.fromtimestamp(video["pubdate"], timezone(timedelta(hours=8))).strftime("%Y%m%d")
        i = bisect_right(days, day)
        if i == 0 or i + 1 >= len(days):
            continue
        raw = re.split("[：:]", title, maxsplit=1)[-1]
        labels = {x.strip() for x in re.split("[、,，]", raw) if x.strip()}
        codes = [
            c
            for c in master["stocks"]
            if full_code(c)
            and stock_name(master, c, day) in labels
            and eligible(master, c, day)
            and eligible(master, c, days[i])
        ]
        mentions += len(codes)
        returns = {}
        for code in codes:
            entry = market[days[i]].get(code, {}).get("open")
            last = market[days[i - 1]].get(code, {}).get("close")
            out = market[days[i + 1]].get(code, {}).get("open")
            if not all(valid_price(x) for x in (entry, last, out)) or entry / last >= 1.095:
                continue
            returns[code] = (out / entry - 1) * 100 - round_trip_pct(100_000, code)
        if returns:
            by_day[days[i]].update(returns)
            rows.append(
                {
                    "date": day,
                    "entry": days[i],
                    "bvid": video["bvid"],
                    "codes": sorted(returns),
                    "ret": mean(returns.values()),
                    "n": len(returns),
                }
            )

    result = {"events": events, "mentions": mentions, "eval": len(rows), "rows": rows}
    if not rows:
        return result
    values = [row["ret"] for row in rows]
    daily = [mean(by_day[d].values()) for d in sorted(by_day)]
    equity = peak = 1
    mdd = 0
    for value in daily:
        equity *= 1 + value / 100
        peak = max(peak, equity)
        mdd = min(mdd, equity / peak - 1)
    result["per_video"] = {
        "win": round(mean(v > 0 for v in values) * 100, 1),
        "mean": round(mean(values), 2),
        "median": round(median(values), 2),
    }
    result["portfolio"] = {
        "days": len(daily),
        "cum": round((equity - 1) * 100, 2),
        "mdd": round(mdd * 100, 2),
        "win": round(mean(v > 0 for v in daily) * 100, 1),
        "start": min(by_day),
        "end": max(by_day),
    }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--up", choices=AUTHORS, default="A")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    meta = json.loads((K / f"meta_{AUTHORS[args.up]}.json").read_text(encoding="utf-8"))
    result = backtest(
        meta,
        load_pickle("data/backtest/cache/marketx_live.pkl"),
        load_pickle("data/alt/v7_security_master.pkl"),
    )
    print({k: v for k, v in result.items() if k != "rows"})
    if not args.dry_run:
        (K / f"up{args.up}_title_backtest.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8"
        )


if __name__ == "__main__":
    main()
