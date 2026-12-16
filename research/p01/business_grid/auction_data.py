"""只在研究目录构建竞价量能核验矩阵，禁止在信号选择或排序时读取。"""

import pickle
from hashlib import sha256
from time import sleep

import numpy as np
import pandas as pd

from . import peers, disclosures
from .settings import OUT, ROOT, check, require, csv, save

FIRST_EXACT = "20250116"
CACHE = OUT / "opening"
PROXY = ROOT / "data/auction/auction_o.pkl"


def download(days):
    api = None
    for i, day in enumerate(days):
        path = CACHE / f"{day}.parquet"
        if path.exists():
            continue
        if api is None:
            api = disclosures.client()
        for attempt in range(5):
            try:
                d = api.stk_auction(
                    trade_date=day, fields="ts_code,trade_date,vol,price,amount"
                )
                require(
                    3500 < len(d) < 8000
                    and d.trade_date.eq(day).all()
                    and d.ts_code.is_unique,
                    "竞价数据不全",
                )
                break
            except Exception as exc:
                if attempt == 4 or "权限" in str(exc):
                    raise RuntimeError(
                        f"{day} {type(exc).__name__} 竞价未取全"
                    ) from None
                sleep(2**attempt)
        temp = path.with_suffix(".tmp")
        d.to_parquet(temp, index=False, compression="zstd")
        temp.replace(path)
        if i % 40 == 0:
            print(i, len(days), day, len(d), flush=True)


def verify(p, days):
    with PROXY.open("rb") as f:
        proxies = pickle.load(f)
    counts = []
    amount = np.zeros_like(p.open, dtype=float)
    shares = np.zeros_like(amount)
    for day in days:
        i = p.pos[day]
        exact = day >= FIRST_EXACT
        if exact:
            path = CACHE / f"{day}.parquet"
            panel = pd.read_parquet(path)
            require(
                panel.ts_code.is_unique and panel.trade_date.eq(day).all(),
                "日期或代码不符",
            )
            quotes = {r.ts_code: (r.price, r.vol, r.amount) for r in panel.itertuples()}
            digest = sha256(path.read_bytes()).hexdigest()
        else:
            quotes = {
                c: (r.get("o"), r.get("vol"), r.get("amt"))
                for c, r in proxies.get(day, {}).items()
            }
            digest = None
        nraw = npos = nprice = 0
        for j in np.flatnonzero(p.bounded[i] & ~p.halted[i] & np.isfinite(p.open[i])):
            nraw += 1
            c = p.codes[j]
            if c not in quotes:
                continue
            px, vol, amt = quotes[c]
            if not all(
                v is not None and np.isfinite(v) and v > 0 for v in (px, vol, amt)
            ):
                continue
            npos += 1
            if abs(px - p.open[i, j]) > 0.0051:
                continue
            nprice += 1
            if exact and abs(amt / vol - px) > max(0.011, px * 0.001):
                continue
            amount[i, j] = amt
            shares[i, j] = vol
        counts.append(
            dict(
                day=day,
                source="match" if exact else "proxy",
                available=len(quotes),
                valid_daily=nraw,
                positive=npos,
                open_match=nprice,
                valid=int((shares[i] > 0).sum()),
                sha256=digest,
            )
        )
    csv("opening/coverage.csv", pd.DataFrame(counts))
    with PROXY.open("rb") as f:
        key = sha256()
        for chunk in iter(lambda: f.read(2**20), b""):
            key.update(chunk)
    np.save(CACHE / "shares.npy", shares)
    np.save(CACHE / "amount.npy", amount)
    save(
        "opening/summary.json",
        dict(
            proxy=key.hexdigest(),
            first_exact=FIRST_EXACT,
            exact=sum(day >= FIRST_EXACT for day in days),
            approx=sum(day < FIRST_EXACT for day in days),
            matched=int((shares > 0).sum()),
        ),
    )
    print(
        pd.DataFrame(counts)
        .groupby("source")[["valid_daily", "positive", "open_match", "valid"]]
        .sum(),
        flush=True,
    )


def main():
    check()
    CACHE.mkdir(exist_ok=True, parents=True)
    days = pd.read_csv(OUT / "market_days.csv", dtype={"day": str}).day.tolist()
    download([d for d in days if d >= FIRST_EXACT])
    p, _ = peers.load_panel()
    verify(p, days)


if __name__ == "__main__":
    main()
