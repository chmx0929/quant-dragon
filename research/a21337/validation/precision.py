"""Recheck market capitalization against independent, unrounded daily fields."""

import time
from io import BytesIO

import numpy as np

from online.a21337 import provider as src
from .data import ARTIFACTS, STORE, END, read, digest, put

ROOT = ARTIFACTS / "precision"


def run():
    ROOT.mkdir(parents=True, exist_ok=True)
    days = np.load(STORE / "days.npy")
    codes = np.load(STORE / "codes.npy")
    start = days.searchsorted("20220101") - 60
    dates = days[start:].tolist() + [
        d
        for d in read(src.CACHE / "snapshot/20261216/calendar.json")["sessions"]
        if d > END
    ]
    market = np.load(STORE / "cap.npy", mmap_mode="r")
    valid = np.load(STORE / "valid.npy", mmap_mode="r")
    pro = src.client()
    mismatches = []
    errors = []
    count = 0
    t0 = time.perf_counter()
    for i, day in enumerate(dates):
        path = ROOT / (day + ".npy")
        if path.exists():
            values = np.load(path)
        else:
            tick = time.perf_counter()
            try:
                q = src.query(
                    pro, "daily_basic", "ts_code,trade_date,total_mv", trade_date=day
                )
                assert (
                    q.trade_date.eq(day).all()
                    and q.ts_code.is_unique
                    and 4000 < len(q) < 6000
                )
                values = q.set_index("ts_code").total_mv.reindex(codes).to_numpy(float)
                fp = BytesIO()
                np.save(fp, values)
                src.atomic(path, fp.getvalue())
            except (src.InputError, AssertionError):
                errors.append(day)
                if len(errors) > 4 and errors[-5] == dates[i - 4]:
                    raise
                time.sleep(5)
                continue
            time.sleep(max(0.01, 1.35 - (time.perf_counter() - tick)))
        if day <= END:
            ix = valid[start + i]
            estimate = (values / 1e4).astype(np.float32)
            delta = ix & (market[start + i] != estimate)
            count += int(ix.sum())
            if delta.any():
                mismatches.append([day, int(delta.sum())])
        if i % 100 == 0:
            print(
                i,
                day,
                count,
                len(mismatches),
                round(time.perf_counter() - t0, 2),
                flush=True,
            )
    if errors:
        raise ValueError(errors)
    put(
        ROOT / "results.json",
        dict(
            valid=count,
            mismatches=mismatches,
            codes=digest(STORE / "codes.npy"),
            files={d: digest(ROOT / (d + ".npy")) for d in dates},
        ),
    )
    print(count, len(mismatches), mismatches[:3], flush=True)


if __name__ == "__main__":
    run()
