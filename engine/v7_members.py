"""v7 实际概念池的日快照；文件日期是获取日期，当日前的回放使用早期来源。"""
from bisect import bisect_right
from datetime import datetime
import json
import os
from pathlib import Path
import pickle
import tempfile
from zoneinfo import ZoneInfo
from filelock import FileLock

from datahub.v7_pit import signal_day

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


def observed_updates(catalog, directory=ARCHIVE, legacy=None, *, cutoff=None, through=None):
    """Only actual vendor membership observations, dated by retrieval rather than requested session."""
    legacy = directory.parent if legacy is None else legacy
    code_names = {v["code"]:k for k,v in catalog.items()}
    events = []
    for path in legacy.glob("ths_????????.json"):
        data = json.loads(path.read_bytes())
        obs = data.get("generated_at")
        if not obs:
            continue
        updates = {code_names[v["code"]]:v["members"] for v in data["themes"].values()
                   if v.get("code") in code_names and v.get("members")}
        if updates:
            events.append((obs, updates))
    recovered = directory.with_name(directory.name+"_verified")
    for path in [*recovered.glob("????????.json"), *directory.glob("????????.json")]:
        data = json.loads(path.read_bytes())
        # static_members and archive:... are fallback labels. Each earlier genuine
        # observation is already carried forward with its own date in this series.
        updates = {code_names[code]:data["members"][k] for k,code in data["concept_codes"].items()
                   if code in code_names and data["sources"].get(k) == "ths_member"}
        events.append((data["observed_at"],updates))
    zone = ZoneInfo("Asia/Shanghai")
    result = {}
    current = {}
    def when(raw):
        dt = datetime.fromisoformat(raw)
        return dt.astimezone(zone) if dt.tzinfo else dt.replace(tzinfo=zone)
    for stamp, updates in sorted(events, key=lambda pair: when(pair[0])):
        day = signal_day(stamp, cutoff)
        if through and day > through:
            continue
        for name, members in updates.items():
            codes = [m["code"] if isinstance(m,dict) else m for m in members]
            if any(not isinstance(code,str) or not code for code in codes):
                raise ValueError(f"Invalid security code in {name} observed at {stamp}")
            current[name] = sorted(set(codes))
        result[day] = dict(current)
    return result


def recover_dated_archives(catalog, directory=ARCHIVE, root=ROOT):
    """Import dated vendor caches with a contemporaneous creation timestamp and matching index codes."""
    from datahub.v7_pit import freeze
    import hashlib
    directory = directory.with_name(directory.name+"_verified")
    by_code = {v["code"]:name for name,v in catalog.items()}
    imports = []
    for p in (root/"data/theme_map").glob("ths_members_????????.pkl"):
        date = p.stem.removeprefix("ths_members_")
        witness = p.with_name("market_theme_heat_"+date+".json")
        if witness.exists():
            meta = json.loads(witness.read_bytes())
            if meta.get("date") == date and meta["generated_at"][:10].replace("-","") == date:
                imports.append((p,meta["generated_at"],{k:v["members"] for k,v in pickle.loads(p.read_bytes()).items()}))
    p = root/"data/plugin/quantbox_ths_members_cache.json"
    if p.exists():
        data = json.loads(p.read_bytes())
        imports.append((p,data["fetched_at"],data["boards"]))
    out = []
    for file,stamp,boards in imports:
        codes = {by_code[code]:code for code,members in boards.items() if code in by_code and members}
        if codes:
            date = datetime.fromisoformat(stamp).strftime("%Y%m%d")
            out.append(freeze(directory/(date+".json"),dict(observed_at=stamp,source=str(file),
                    source_sha256=hashlib.sha256(file.read_bytes()).hexdigest(),concept_codes=codes,
                    sources={n:"ths_member" for n in codes},members={n:boards[c] for n,c in codes.items()})))
    return out


def capture(pro, catalog, now, directory=ARCHIVE, *, fallback=None, clock=None):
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
        # 调用方可注入完成时钟。批量获取不能将开始时间当作全部成员的可用时间。
        finished = clock() if clock is not None else now
        if finished < now or finished.strftime("%Y%m%d") != day:
            raise ValueError("抓取跨日或完成时钟早于开始，不能发布到原日期")
        data = {"observed_at": finished.isoformat(), "source": "ths_member",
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
    def clock():
        return datetime.now(ZoneInfo("Asia/Shanghai"))
    return capture(get_pro(), catalog, clock(), fallback=members, clock=clock)


if __name__ == "__main__":
    print(capture_today())
