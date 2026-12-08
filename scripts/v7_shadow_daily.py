"""Archive the two closing signals and update their isolated forward paper accounts.

python -m scripts.v7_shadow_daily --date YYYYMMDD
"""
import argparse
from datetime import datetime, time, timedelta, timezone
import json
from pathlib import Path
import pickle
import tempfile

from filelock import FileLock

from scripts import quant_v7 as daily
from config import v7 as V7
from scripts.v7_reconcile import write_json_atomic


DIRECTORY = daily.LIVE / "v7_shadow"
SHANGHAI = timezone(timedelta(hours=8))


def _before_next_open(day, now):
    close_day = datetime.strptime(day, "%Y%m%d").date()
    if close_day == now.date():
        return now.time() >= time(15)
    if close_day > now.date():
        return False
    # A late rerun may only create a new forward signal before the first
    # subsequent trading open. Restoring a previously frozen file needs no API.
    first = (close_day + timedelta(days=1)).strftime("%Y%m%d")
    end = now.strftime("%Y%m%d")
    opened = daily._trade_days(daily._pro(), first, end)
    return not opened or (opened[0] == end and now.time() < time(9, 15))


def freeze(day, cache, plan, directory, now=None):
    path = Path(directory) / "signals" / (day + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", timeout=30):
        if path.is_file():
            return json.loads(path.read_bytes())
        now = datetime.now(SHANGHAI) if now is None else now.astimezone(SHANGHAI)
        if not _before_next_open(day, now):
            raise ValueError(f"{day} 错过首次前向记录时段，不能用事后选股补造信号")
        if (not plan or plan["date"] != day or plan["rule_profile"] != V7.RULE_PROFILE
                or set(plan["groups"]) != {"train_net", "stock_bull_7_28_56"}):
            raise ValueError(f"缺少 {V7.RULE_PROFILE} 及其 7/28/56 对照的完整收盘候选")
        snapshot = dict(plan, observed_at=now.isoformat(timespec="seconds"), equity_cache=Path(cache).name)
        write_json_atomic(path, snapshot)
        return snapshot


def observe(day, market, cache, signals, *, directory=DIRECTORY):
    archived = freeze(day, cache, signals, directory)
    from scripts.v7_shadow_account import advance
    return advance(day, market, cache, archived, directory=Path(directory))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", help="待归档或更新的已收盘交易日")
    parser.add_argument("--cache", type=Path)
    args = parser.parse_args()
    day = args.date or daily.expected_day()
    cache = args.cache or (daily.LIVE_CACHE if daily.LIVE_CACHE.is_file() else daily._latest_marketx())
    if cache is None:
        raise ValueError("缺少股票日行情")
    with cache.open("rb") as stream:
        market = pickle.load(stream)
    if day not in market:
        raise ValueError(f"股票日行情缺少 {day}")
    signal_file = DIRECTORY / "signals" / (day + ".json")
    signals = None
    if not signal_file.is_file():
        if max(market) != day:
            raise ValueError("仅接受最新收盘的首次前向记录；旧日核对请使用已冻结的计划")
        with tempfile.TemporaryDirectory() as tmp:
            rc, record, err = daily.run_pick(cache, daily.V7.TYPES, day, print,
                                             pick_out=Path(tmp) / "pick.json", include_shadow=True)
        if rc or record is None:
            raise RuntimeError(f"选股失败 ({rc}): {err}")
        signals = record["_shadow_signals"]
    observe(day, market, cache, signals)
    print(f"{day} 纸面信号及两组账户已归档至 {DIRECTORY}")


if __name__ == "__main__":
    main()
