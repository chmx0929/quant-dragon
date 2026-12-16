"""按交易日独立下载横截面，核对回放的原始市值、价格与边界。"""

from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
from unittest.mock import patch
import argparse
import json
import numpy as np
import pandas as pd
from . import gross, panel, vintage, manual
from .common import init, table, digest, dump
from ..settings import OUT, require

NAMES = {
    "daily_basic": ("total_mv", "circ_mv"),
    "daily": ("open", "high", "low", "close", "pre_close", "pct_chg", "amount"),
    "adj_factor": ("adj_factor",),
    "stk_limit": ("up_limit", "down_limit"),
}
KEYS = {
    "adj_factor": "factor",
    "up_limit": "ceiling",
    "down_limit": "floor",
    "total_mv": "mv",
}


def folder():
    return gross.DIR / "spot"


def obtain(a, source):
    root = folder()
    days = a.p.days[a.begin : a.stop]
    tasks = [(source, d, {"trade_date": d}) for d in days]
    start = perf_counter()
    log = []
    with patch.object(vintage, "SRC", root), ThreadPoolExecutor(4) as ex:
        for i, data in enumerate(ex.map(vintage.one, tasks), 1):
            log.append(data)
            if i % 150 == 0:
                print(
                    "daily",
                    source,
                    i,
                    len(tasks),
                    round(perf_counter() - start, 1),
                    flush=True,
                )
    table(root / (source + ".csv"), pd.DataFrame(log))
    print("source", source, len(tasks), flush=True)


def check(a, source):
    root = folder()
    p = a.p
    paths = pd.read_csv(root / (source + ".csv"), dtype={"key": str})
    require(paths.key.to_list() == p.days[a.begin : a.stop], "抽样日期断档")
    z = {key: np.full((a.stop, len(p.codes)), np.nan) for key in NAMES[source]}
    for t, row in enumerate(paths.itertuples(), a.begin):
        day = p.days[t]
        name = root / source / (day + ".parquet")
        require(row.sha256 == digest(name), "行情文件被替换")
        bar = pd.read_parquet(name, use_threads=False)
        col = bar.ts_code.map(p.col)
        valid = col.notna()
        at = col[valid].to_numpy(int)
        for key, block in z.items():
            v = bar.loc[valid, key].to_numpy(float)
            if key == "total_mv":
                v = v / 1e4
            block[t, at] = v
    entries = []
    differences = []
    active = p.available[: a.stop].copy()
    active[: a.begin] = False
    with np.load(manual.PRICE) as raw:
        for key, r in z.items():
            field = KEYS.get(key, key)
            if key == "total_mv":
                cap = np.load(OUT / "daily_cap.npy", mmap_mode="r")
                original = np.full_like(r, np.nan)
                found = [j for j, c in enumerate(p.codes) if c in p.all_col]
                original[:, found] = cap[
                    : a.stop, [p.all_col[p.codes[j]] for j in found]
                ]
                r = r.astype(np.float32)
            else:
                original = raw[field][: a.stop]
            tol = 0.05 if key == "amount" else 1e-7
            ok = np.isclose(original, r, rtol=1e-8, atol=tol, equal_nan=True)
            t, j = np.where(active & ~ok)
            summary = dict(
                column=field,
                active=int(active.sum()),
                mismatch=len(t),
                valid=int(np.isfinite(r[active]).sum()),
                blocked=int(a.risk.all[t, j].sum()),
                nonempty=int(np.isfinite(original[t, j]).sum()),
            )
            entries.append(summary)
            print(summary, flush=True)
            differences.append(
                pd.DataFrame(
                    dict(
                        day=np.asarray(p.days)[t],
                        code=np.asarray(p.codes)[j],
                        t=t,
                        j=j,
                        field=field,
                        original=original[t, j],
                        external=r[t, j],
                        blocked=a.risk.all[t, j],
                    )
                )
            )
    out = root / (source + ".npz")
    np.savez_compressed(out, **z)
    table(root / (source + "_diff.parquet"), pd.concat(differences, ignore_index=True))
    dump(
        root / (source + "_summary.json"),
        dict(
            results=entries, source=digest(root / (source + ".csv")), data=digest(out)
        ),
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--names", nargs="+", default=list(NAMES))
    cli.add_argument("--reuse", action="store_true")
    opt = cli.parse_args()
    init()
    a = panel.assets()
    for source in opt.names:
        if not opt.reuse:
            obtain(a, source)
        check(a, source)


def load(name):
    z = folder() / (name + ".npz")
    require(
        digest(z)
        == json.loads((folder() / (name + "_summary.json")).read_bytes())["data"],
        "补拉行情指纹异常",
    )
    with np.load(z) as data:
        return {k: data[k] for k in data.files}


if __name__ == "__main__":
    main()
