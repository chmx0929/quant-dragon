"""v7 实际概念池的日快照；文件日期是获取日期，当日前的回放使用早期来源。"""
from bisect import bisect_right
from datetime import datetime
import json
import os
from pathlib import Path
import pickle
import tempfile
from filelock import FileLock

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "data/member_snapshots/v7"
CATALOG = ROOT / "data/ths/concept_daily.pkl"


def available(directory=ARCHIVE):
    return sorted(p.stem for p in directory.glob("????????.json") if p.stem.isdigit())


def as_of(day, dates):
    idx = bisect_right(dates, day)
    return dates[idx-1] if idx else None


def read(observed, directory=ARCHIVE):
    blob = json.loads((directory / (observed + ".json")).read_text(encoding="utf8"))
    return blob["members"]


def capture(pro, catalog, now, directory=ARCHIVE, *, fallback=None):
    """归档策略可见的成员及逐概念来源，缺失接口保留最近已知的集合。"""
    day = now.strftime("%Y%m%d")
    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / (day + ".json")
    with FileLock(str(dest) + ".lock", timeout=60):
        if dest.exists():
            return dest
        members, sources = {}, {}
        prior_day = as_of(day, available(directory))
        prior = read(prior_day, directory) if prior_day else {}
        for name, series in sorted(catalog.items()):
            try:
                frame = pro.ths_member(ts_code=series["code"])
            except Exception:
                frame = None
            codes = [] if frame is None or frame.empty else sorted(set(frame["con_code"].dropna().astype(str)) - {""})
            sources[name] = "ths_member"
            if not codes:
                codes = sorted(prior.get(name) or (fallback or {}).get(name) or [])
                sources[name] = f"archive:{prior_day}" if name in prior else "static_members"
            if not codes:
                raise ValueError(f"概念成分为空 {name}")
            members[name] = codes
        if not members:
            raise ValueError("概念日线目录为空")
        data = {"observed_at": now.isoformat(timespec="seconds"), "source": "ths_member",
                "sources": sources, "concept_codes": {n: catalog[n]["code"] for n in members}, "members": members}
        with tempfile.NamedTemporaryFile("w", encoding="utf8", dir=directory, delete=False) as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
            tmp = Path(f.name)
        try:
            os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)
    return dest


def capture_today():
    from datahub.rate_limit import get_pro
    with CATALOG.open("rb") as f:
        catalog = pickle.load(f)
    from config.v7 import CONCEPT_POOL_MIN_MEMBERS
    with (ROOT / "data/backtest/cache/ths_narrow_739.pkl").open("rb") as f:
        members = pickle.load(f)
    catalog = {n: series for n, series in catalog.items() if len(members.get(n, ())) >= CONCEPT_POOL_MIN_MEMBERS}
    return capture(get_pro(), catalog, datetime.now().astimezone(), fallback=members)


if __name__ == "__main__":
    print(capture_today())
