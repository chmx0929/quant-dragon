"""Backfill dated fine industries or capture today's production classifications."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from datahub import v7_pit  # noqa: E402
from datahub.rate_limit import get_pro  # noqa: E402
from engine import v7_members  # noqa: E402
from config import v7 as V7  # noqa: E402


def backfill(start, end, workers=3):
    pro = get_pro()
    cal = pro.trade_cal(exchange="SSE",start_date=start,end_date=end,is_open="1",fields="cal_date,is_open")
    days = sorted(set(cal.loc[cal.is_open.astype(str) == "1", "cal_date"].astype(str)))
    if not days:
        raise ValueError("Empty SSE trading calendar")
    def fetch(day):
        try:
            v7_pit.fetch_fine(pro,day)
            return day, None
        except Exception as exc:
            return day, type(exc).__name__ + ": " + str(exc)[:100]
    missing = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for i, (day, err) in enumerate(pool.map(fetch,days),1):
            if err:
                missing[day] = err
            if i%100 == 0:
                print(f"{i}/{len(days)} dates, {len(missing)} missing",flush=True)
    print(f"{len(days)-len(missing)}/{len(days)} dated listings; missing={missing}",flush=True)
    return missing


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action", choices=("backfill","capture","recover"))
    # Two calendar days per required session allows for weekends and exchange holidays.
    first = datetime.strptime(V7.HISTORY_START, "%Y%m%d") - timedelta(days=2 * V7.START_TDAYS)
    ap.add_argument("--start", default=first.strftime("%Y%m%d"))
    ap.add_argument("--end", default=datetime.now(v7_pit.MARKET_TZ).strftime("%Y%m%d"))
    ap.add_argument("--workers", type=int, default=3)
    args = ap.parse_args()
    if args.action == "backfill":
        backfill(args.start,args.end,args.workers)
    elif args.action == "recover":
        import pickle
        with v7_members.CATALOG.open("rb") as f:
            for path in v7_members.recover_dated_archives(pickle.load(f)):
                print(path)
        print(v7_pit.recover_proxy_observation(ROOT/"reports/v7_sector_comparison/fund_qfq_full/etf.json",
                                               ROOT/"data/etf/industry_etf.pkl"))
    else:
        print(v7_pit.capture_proxies())
        print(v7_pit.fetch_fine(get_pro(),datetime.now(v7_pit.MARKET_TZ).strftime("%Y%m%d")))
        print(v7_members.capture_today())
