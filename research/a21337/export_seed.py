"""从 2026-12-16 已有证据提取一次性起点。离线维护用，严禁将未来披露回填旧快照。"""

import hashlib
import json
from pathlib import Path

import pandas as pd

from config import a21337 as cfg
from online.a21337.provider import add
from research.p01.business_grid.discovery import event_checks, pool
from .common import SRC, ROOT, load, TAPES
from .names import sources


def seed():
    day = cfg.PREVIOUS_DAY
    evidence = (
        TAPES / "decisions/witness/history/anchors/accounts/extension/results" / day
    )
    cases = set()
    for name in ("cases_old", "cases_close", "extra_close"):
        frame = pd.read_csv(
            evidence / (name + ".csv"), dtype=str, keep_default_na=False
        )
        until = frame["end" if "end" in frame else "until"]
        assert (frame.start <= day).all()
        for row in frame[(until == "") | (until > day)].itertuples():
            cases.add((row.code, row.start, getattr(row, "party", ""), row.opening))
    vest = event_checks.load("verified")
    windows = set()
    for row in vest[(~vest.estimated) & (vest.close_seen <= day)].itertuples():
        lo = add(min(row.first, row.alternate), -cfg.UNLOCK_DAYS)
        hi = add(max(row.first, row.alternate), 30 if row.kind == "条件" else 60)
        if hi >= day:
            windows.add((row.code, lo, hi))
    folder = (
        SRC / "discovery/reviewed/gross/strict/forward" / day / "source/share_float"
    )
    floats = pd.concat(
        [
            pd.read_parquet(p, columns=["ts_code", "ann_date", "float_date"])
            for p in [pool.SOURCE / "float.parquet", *sorted(folder.glob("*.parquet"))]
        ]
    )
    floats = floats[(floats.ann_date <= day) & (floats.float_date > day)]
    return dict(
        asof=day,
        cases=sorted(cases),
        windows=sorted(windows),
        unlocks=sorted(set(floats.itertuples(index=False, name=None))),
    )


def labels():
    codes = sorted(
        set(load("recent", "graph_codes").tolist())
        | set(pd.read_pickle(ROOT / "research/selection_lab/industry_map.pkl"))
    )
    rows = sources(codes)
    assert not any(
        v in {"西部大开发", "新疆振兴", "ST板块", "次新股"} for r in rows for v in r[0]
    )
    return dict(
        asof="20261116",
        catalog=cfg.CONCEPTS,
        stocks={code: row for code, row in zip(codes, rows, strict=True) if any(row)},
    )


def export(dest: Path):
    dest.mkdir(exist_ok=True, parents=True)
    for name, data in (("risk", seed()), ("labels", labels())):
        # 逐行按股票/事件存储，方便核验和版本差异审查。
        rows = []
        for key, value in data.items():
            if isinstance(value, list):
                body = (
                    "["
                    + ",\n".join(json.dumps(row, ensure_ascii=False) for row in value)
                    + "]"
                )
            elif isinstance(value, dict):
                body = (
                    "{"
                    + ",\n".join(
                        json.dumps(k) + ":" + json.dumps(row, ensure_ascii=False)
                        for k, row in value.items()
                    )
                    + "}"
                )
            else:
                body = json.dumps(value)
            rows.append(json.dumps(key) + ":" + body)
        raw = ("{\n" + ",\n".join(rows) + "\n}\n").encode("utf8")
        (dest / (name + ".json")).write_bytes(raw)
        print(name, len(raw), hashlib.sha256(raw).hexdigest())


if __name__ == "__main__":
    export(ROOT / "config/a21337_data")
