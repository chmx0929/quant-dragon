"""Dated V7 fine-industry constituents and observed ETF proxy decisions."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import pickle
import tempfile
from bisect import bisect_left
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

from filelock import FileLock

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / "data/v7_membership"
FINE = STORE / "fine"
PROXIES = STORE / "proxies"
MARKET_TZ = ZoneInfo("Asia/Shanghai")
MAX_CARRY_DAYS = 14


def read(path):
    data = path.read_bytes()
    if path.suffix == ".gz":
        data = gzip.decompress(data)
    return json.loads(data)


def freeze(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock"):
        if path.exists():
            return path
        raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
        if path.suffix == ".gz":
            raw = gzip.compress(raw, compresslevel=2, mtime=0)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as fh:
            fh.write(raw)
            tmp = Path(fh.name)
        try:
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    return path


def fetch_fine(pro, day, directory=FINE):
    """Fetch a vendor-dated complete daily listing. Unknown industries stay absent."""
    path = directory / (day + ".json.gz")
    if path.exists():
        return path
    records = {}
    all_codes = set()
    for offset in range(0, 100_000, 7000):
        df = pro.bak_basic(trade_date=day, fields="trade_date,ts_code,industry", limit=7000, offset=offset)
        if df is None or (not offset and df.empty):
            raise ValueError(f"No bak_basic daily listing for {day}")
        for r in df.fillna("").itertuples():
            if r.trade_date != day or not r.ts_code or r.ts_code in all_codes:
                raise ValueError(f"Invalid or duplicate daily listing for {day}")
            all_codes.add(r.ts_code)
            if str(r.industry).strip():
                records[r.ts_code] = str(r.industry).strip()
        if len(df) < 7000:
            break
    if not records:
        raise ValueError(f"No dated industry assignments for {day}")
    return freeze(path, dict(effective=day, observed_at=datetime.now(MARKET_TZ).isoformat(timespec="seconds"),
                             source="Tushare.bak_basic", rows=len(all_codes), assignments=records))


def query_fine(day, directory=FINE):
    path = directory/(day+".json.gz")
    if not path.exists():
        return None, {"source":"unavailable", "effective":day}
    doc = read(path)
    if doc["effective"] != day:
        raise ValueError(f"Dated fine-industry archive mismatch: {path}")
    assignments = doc.pop("assignments")
    if doc.get("source") == "Tushare.bak_basic":
        dates = _fine_dates(directory, directory.stat().st_mtime_ns)
        end = bisect_left(dates, day)
        shapes = [_fine_shape(directory / (d + ".json.gz")) for d in dates[max(0, end-20):end]]
        reason = _quality_reason(assignments, shapes)
        if reason:
            return None, dict(doc, quality=reason)
    return assignments, doc


@lru_cache(maxsize=8)
def _fine_dates(directory, directory_version):
    # Files are published immutably. A new or removed file changes its directory version.
    return tuple(sorted(p.name[:8] for p in directory.glob("????????.json.gz")))


@lru_cache(maxsize=128)
def _fine_shape(path):
    assignments = read(path)["assignments"]
    return len(assignments), frozenset(assignments.values())


def _quality_reason(assignments, history):
    if not history:
        return None
    expected = median(n for n,_ in history)
    if len(assignments) < expected * 0.8:
        return "stock_coverage_below_80pct_of_prior_median"
    recent = [labels for count,labels in history if count >= expected*0.8][-3:]
    labels = set(assignments.values())
    similar = sum(len(labels & old) >= 0.7 * len(labels | old) for old in recent)
    if similar <= len(recent)//2:
        return "taxonomy_overlap_below_70pct_with_prior_majority"
    return None


def prior_fine(day, directory):
    """Use the most recent complete compatible snapshot within 14 calendar days."""
    if not directory.exists():
        return None, None
    dates = _fine_dates(directory, directory.stat().st_mtime_ns)
    earliest = (datetime.strptime(day,"%Y%m%d") - timedelta(days=MAX_CARRY_DAYS)).strftime("%Y%m%d")
    for prior in reversed(dates[bisect_left(dates,earliest):bisect_left(dates,day)]):
        assignments, metadata = query_fine(prior, directory)
        if assignments is not None:
            return assignments, metadata
    return None, None


def industry_for_signal(day, mode="dated", *, directory=None, static_file=None, today=None):
    """Use dated assignments even on the current day. Keep today for caller compatibility."""
    directory = FINE if directory is None else directory
    static_file = ROOT / "research/selection_lab/industry_map.pkl" if static_file is None else static_file
    if mode not in ("dated", "legacy-static"):
        raise ValueError(f"Unknown industry source {mode!r}")
    if mode == "dated":
        assignments, metadata = query_fine(day, directory)
        if assignments is not None:
            return assignments, metadata
        assignments, earlier = prior_fine(day, directory)
        if assignments is not None:
            return assignments, dict(earlier, fallback="prior_dated", requested_day=day,
                                     requested_quality=metadata.get("quality","unavailable"))
        return {}, dict(metadata, fallback="no_prior_assignment", requested_day=day)
    return pickle.loads(static_file.read_bytes()), dict(source="legacy_static", effective=None,
              fallback="explicit", requested_day=day)


def capture_proxies(path=None, directory=PROXIES, now=None):
    """Archive exactly the proxy mapping visible at capture time or later."""
    path = path or ROOT / "data/etf/industry_etf.pkl"
    raw = path.read_bytes()
    now = now or datetime.now(MARKET_TZ)
    now = now.astimezone(MARKET_TZ) if now.tzinfo else now.replace(tzinfo=MARKET_TZ)
    stamp = now.strftime("%Y%m%d")
    data = pickle.loads(raw)
    codes = {sector: record["code"] for sector,record in data.items()}
    if not codes or not all(codes.values()):
        raise ValueError("Empty production sector-to-fund mapping")
    # Retain the last observed history by instrument if a later decision replaces its proxy.
    from datahub.pickle_io import write_pickle
    quote_dir = directory.parent/"fund_quotes"
    quote_dir.mkdir(parents=True,exist_ok=True)
    for code, record in {v["code"]:v for v in data.values()}.items():
        if "dates" in record:
            dest = quote_dir/(code+".pkl")
            with FileLock(str(dest)+".lock"):
                old = pickle.loads(dest.read_bytes()) if dest.exists() else None
                if old is None or set(old["dates"]).issubset(record["dates"]):
                    write_pickle(dest,record)
    return freeze(directory/(stamp+".json"), dict(effective=stamp, observed_at=now.isoformat(),
                  source=str(path), source_sha256=hashlib.sha256(raw).hexdigest(), mapping=codes))


def signal_day(observed_at, cutoff):
    """上海时间截止点当刻可用。只有日期或晚于截止点的记录从次日起向后查找。"""
    dt = datetime.fromisoformat(observed_at)
    local = dt.astimezone(MARKET_TZ) if dt.tzinfo else dt
    if cutoff and (len(observed_at.strip()) <= 10 or local.time() > datetime.strptime(cutoff, "%H:%M:%S").time()):
        local += timedelta(days=1)
    return local.strftime("%Y%m%d")


def proxy_history(directory, through, *, cutoff=None):
    history = {}
    for path in sorted(directory.glob("????????.json")):
        day = path.stem
        if day > through:
            break
        doc = read(path)
        time = datetime.fromisoformat(doc["observed_at"])
        stamp = (time.astimezone(MARKET_TZ) if time.tzinfo else time).strftime("%Y%m%d")
        if doc["effective"] != day or stamp > day:
            raise ValueError(f"Proxy snapshot with future observation: {day}")
        available = max(day, signal_day(doc["observed_at"], cutoff))
        if available <= through:
            history[available] = doc
    return history


def proxy_quote(code, quotes_by_code, directory):
    if code in quotes_by_code:
        return quotes_by_code[code]
    path = directory.parent / "fund_quotes" / (code + ".pkl")
    if not path.exists():
        return None
    row = pickle.loads(path.read_bytes())
    if row.get("code") != code:
        raise ValueError(f"Archived ETF quote has the wrong instrument code for {code}")
    return row


def proxies_for_signal(day, quotes, *, directory=None, today=None):
    """Return ETF prices only for proxy decisions seen by the signal close or that evening."""
    directory = PROXIES if directory is None else directory
    history = proxy_history(directory, day)
    if not history:
        today = today or datetime.now(MARKET_TZ).strftime("%Y%m%d")
        if today == day:
            return quotes, dict(source="current_mapping", effective=day, requested_day=day)
        return {}, dict(source="no_observed_mapping", effective=None, requested_day=day)
    effective = max(history)
    doc = history[effective]
    by_code = {row["code"]:row for row in quotes.values()}
    selected, missing = {}, {}
    for sector, code in doc["mapping"].items():
        quote = proxy_quote(code, by_code, directory)
        dates = quote.get("dates", ()) if quote is not None else ()
        if not len(dates) or min(dates) > day:
            missing[sector] = code
        else:
            selected[sector] = quote
    return selected, {k:doc[k] for k in ("effective","observed_at","source","source_sha256") if k in doc} | {
        "requested_day":day, "industries":len(selected), "no_price_history_as_of_signal":missing}


def recover_proxy_observation(report, mapping, directory=PROXIES):
    """A dated pre-existing run's exact mapping hash establishes the earliest provable observation."""
    raw = report.read_bytes()
    meta = json.loads(raw)["meta"]
    codes = {name: rec["code"] for name,rec in pickle.loads(mapping.read_bytes()).items()}
    payload = json.dumps(sorted(codes.items()), ensure_ascii=False,separators=(",",":")).encode()
    if hashlib.sha256(payload).hexdigest() != meta["industry_etf"]["mapping_sha256"]:
        raise ValueError("Historical run references a different ETF mapping")
    stamp = datetime.fromisoformat(meta["generated_at"]).strftime("%Y%m%d")
    return freeze(directory/(stamp+".json"),dict(effective=stamp,observed_at=meta["generated_at"],
                  source=str(report),source_sha256=hashlib.sha256(raw).hexdigest(),mapping=codes))
