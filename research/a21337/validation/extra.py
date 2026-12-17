"""Collect date-stamped turnover/valuation and order-flow fields into isolated research storage."""

from __future__ import annotations

import argparse
import io
import time

import numpy as np

from .data import ARTIFACTS, STORE, END, read, put, digest
from online.a21337 import provider as src


COLUMNS = {
    "daily_basic": "total_mv circ_mv turnover_rate turnover_rate_f volume_ratio pe_ttm pb ps_ttm dv_ttm".split(),
    "moneyflow": "buy_sm_amount sell_sm_amount buy_md_amount sell_md_amount buy_lg_amount sell_lg_amount buy_elg_amount sell_elg_amount net_mf_amount".split(),
}
C = [x for q in COLUMNS.values() for x in q]
PATH = ARTIFACTS / "extra"


def check_frame(frame, day):
    assert (
        2200 <= len(frame) < 6000
        and frame.ts_code.is_unique
        and frame.trade_date.eq(day).all()
    )


def fetch(pro, day, codes, delay):
    rows = []
    for name, keys in COLUMNS.items():
        tic = time.perf_counter()
        q = src.query(
            pro, name, ",".join(["ts_code", "trade_date", *keys]), trade_date=day
        )
        check_frame(q, day)
        raw = q.set_index("ts_code").reindex(codes)[keys].to_numpy(np.float32)
        assert np.isfinite(raw[:, 0]).sum() > 1900
        rows.append(raw)
        time.sleep(max(0.0, delay - (time.perf_counter() - tic)))
    return np.column_stack(rows)


def collect(delay=0.42):
    PATH.mkdir(parents=True, exist_ok=True)
    pro = src.client()
    tic = time.perf_counter()
    days = np.load(STORE / "days.npy").tolist()
    codes = np.load(STORE / "codes.npy")
    cal = read(src.CACHE / "snapshot/20261216/calendar.json")
    days += [d for d in cal["sessions"] if d > END]
    assert len(days) == len(set(days)) and days[-1] == "20261216"
    info = {"columns": C, "codes": digest(STORE / "codes.npy"), "days": days}
    if (PATH / "schema.json").exists():
        assert info == read(PATH / "schema.json")
    put(PATH / "schema.json", info)
    missing = []
    for j, day in enumerate(days):
        path = PATH / (day + ".npz")
        if path.exists():
            with np.load(path) as z:
                assert (
                    z["frame"].shape == (len(codes), len(C)) and z["day"].item() == day
                )
            continue
        try:
            arr = fetch(pro, day, codes, delay)
            fp = io.BytesIO()
            np.savez_compressed(fp, frame=arr, day=day)
            src.atomic(path, fp.getvalue())
        except (src.InputError, AssertionError) as error:
            print("missing", day, type(error).__name__, flush=True)
            missing.append(day)
            if len(missing) >= 4 and missing[-4] == days[j - 3]:
                raise
            time.sleep(5.0)
        if j % 60 == 0:
            print(j, len(days), day, round(time.perf_counter() - tic, 1), flush=True)
    if missing:
        raise ValueError(missing)
    put(
        PATH / "fingerprints.json", {day: digest(PATH / (day + ".npz")) for day in days}
    )
    print("complete", len(days), round(time.perf_counter() - tic, 2), flush=True)


def load(a):
    schema = read(PATH / "schema.json")
    assert (a.days == schema["days"][: a.n]).all() and schema["columns"] == C
    assert digest(STORE / "codes.npy") == schema["codes"]
    full = PATH / "fingerprints.json"
    hashes = read(full) if full.exists() else {}
    frames = []
    for day in a.days:
        path = PATH / (day + ".npz")
        if hashes:
            assert digest(path) == hashes[day]
        with np.load(path) as z:
            assert z["day"].item() == day
            frames.append(z["frame"])
    return np.stack(frames)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--delay", type=float, default=0.42)
    args = p.parse_args()
    collect(args.delay)
