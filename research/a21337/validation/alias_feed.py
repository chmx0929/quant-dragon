"""Retrieve exchange-era security histories for the three renamed main-board tickers."""

from __future__ import annotations
import argparse
import pandas as pd

from . import identity, issuer_check
from .data import read, put, digest

ROOT = identity.ROOT / "aliases"
SOURCES = {
    "stk_limit": "ts_code,trade_date,pre_close,up_limit,down_limit",
    "stk_auction_o": "ts_code,trade_date,open,vol,amount",
    "stock_st": "ts_code,trade_date",
    "suspend_d": "ts_code,trade_date,suspend_type,suspend_timing",
    "share_float": "ts_code,ann_date,float_date",
}


def run(fetch=False, gap=0.85):
    src = issuer_check.Loader(gap) if fetch else None
    info = {}
    ROOT.mkdir(exist_ok=True, parents=True)
    for old, new, day, _ in identity.CHANGES:
        for code in (old, new):
            info[code] = {}
            for name in ["news", *SOURCES]:
                path = ROOT / (code + "_" + name + ".parquet")
                if not path.is_file() and fetch:
                    if name == "news":
                        df = src.news(code, "19900101", "20200131")
                    else:
                        df = src.fetch(
                            name,
                            SOURCES[name],
                            ts_code=code,
                            start_date="20100101"
                            if name == "share_float"
                            else "20151201",
                            end_date="20200131",
                            **({"suspend_type": "S"} if name == "suspend_d" else {}),
                        )
                    assert df.ts_code.eq(code).all()
                    assert len(df) < 1500 if name != "news" else True
                    df.to_parquet(path, index=False, compression="zstd")
                df = pd.read_parquet(path)
                info[code][name] = dict(sha=digest(path), n=len(df))
            print(code, [v["n"] for v in info[code].values()], flush=True)
    path = ROOT / "manifest.json"
    if fetch:
        put(path, info)
    assert read(path) == info


def table(code, name):
    p = ROOT / (code + "_" + name + ".parquet")
    assert digest(p) == read(ROOT / "manifest.json")[code][name]["sha"]
    return pd.read_parquet(p)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--fetch", action="store_true")
    p.add_argument("--gap", type=float, default=0.85)
    a = p.parse_args()
    run(a.fetch, a.gap)
