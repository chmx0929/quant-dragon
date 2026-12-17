"""Test the incremental value of reported order flow and current peer-group corroboration."""

from __future__ import annotations

import argparse
import gc
import time

import numpy as np

from engine import a21337_flow as fields
from engine.a21337_flow import COLUMNS, KEYS, now
from . import discount, learn, factors, extra
from .data import OUT, DEV, END, tape, put, digest, load

VALUES = OUT / "flow"
ROOT = VALUES / "verified"
LABELS = ("m000", "m050", "m100", "m160", "m200", "m300", "m2", "w100", "w200", "mneg", "ma100", "ma200")


def rows(frame, amount):
    cols = [extra.C.index(name) for name in fields.BASIC + fields.FUNDS]
    return fields.rows(frame[:, cols], amount)


def eligible(a, z):
    ok = learn.eligible(a)
    ok[:60] = False
    ok[60:] &= fields.availability(z, a.valid[60:])
    return ok


def prepare(full=False):
    a = tape(END if full else DEV)
    first = int(a.days.searchsorted(DEV, "right")) if full else 60
    root = VALUES / ("later" if full else "early")
    root.mkdir(parents=True, exist_ok=True)
    fn = root / "values.npy"
    vals = np.lib.format.open_memmap(
        fn, mode="w+", dtype=np.float32, shape=(a.n - first, len(a.codes), len(COLUMNS))
    )
    tic = time.perf_counter()
    q = extra.load(a)
    ok = a.valid & np.isfinite(q[:, :, 0]) & np.isfinite(a.cap)
    mismatch = np.abs(q[:, :, 0] / 1e4 - a.cap) > 0.00001 * np.maximum(a.cap, 1.0)
    source = dict(
        covered=int(ok.sum()), mv_different=int((mismatch & ok).sum()), valid=int(a.valid.sum())
    )
    print("coverage", source, flush=True)
    x = np.full((a.n, len(a.codes), len(KEYS)), np.nan, np.float32)
    for i in range(first - 19, a.n):
        x[i] = rows(q[i], a.features[i, :, 7])
    del q
    source["flow"] = int(np.sum(np.isfinite(x[first:, :, 4]) & a.valid[first:]))
    source["raw"] = int(a.valid[first:].sum())
    offset = 0
    for tag in ("past", "recent"):
        old = load(tag, "members")
        cols = a.codes.searchsorted(load(tag, "graph_codes"))
        for t in range(max(offset, first), min(offset + len(old), a.n)):
            index = old[t - offset]
            group = np.full((len(a.codes), index.shape[1]), -1, np.int32)
            group[cols] = np.where(index >= 0, cols[index], -1)
            vals[t - first] = now(x[t - 19 : t + 1], a.valid[t], group)
            if (t - first) % 300 == 0:
                print(t, a.days[t], round(time.perf_counter() - tic, 2), flush=True)
        offset += len(old)
    vals.flush()
    put(
        root / "index.json",
        dict(sources=source, columns=COLUMNS, start=a.days[first], end=a.days[-1], hash=digest(fn)),
    )
    print("done", source, round(time.perf_counter() - tic, 1), flush=True)


def get(a):
    val = np.load(VALUES / "early/values.npy", mmap_mode="r")
    if a.days[-1] <= DEV:
        return val[: a.n - 60]
    return np.concatenate((val, np.load(VALUES / "later/values.npy", mmap_mode="r")))[: a.n - 60]


class Combined:
    def __init__(self, a):
        self.x = factors.get(a)
        self.z = get(a)

    def __getitem__(self, key):
        return np.column_stack((self.x[key], self.z[key]))


def train(start, stop, tasks, threads):
    a = tape(END if stop >= 2024 else DEV)
    x = Combined(a)
    valid = eligible(a, x.z)
    m = factors.daily(a)
    for task in tasks:
        for year in range(start, stop + 1):
            discount.train(a, valid, x, m, task, year, threads, destination=ROOT, additional=COLUMNS)
            gc.collect()


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--prepare", action="store_true")
    cli.add_argument("--train", action="store_true")
    cli.add_argument("--start", type=int, default=2020)
    cli.add_argument("--stop", type=int, default=2023)
    cli.add_argument("--threads", type=int, default=8)
    cli.add_argument("--tasks", nargs="+", choices=list(LABELS), default=list(LABELS))
    opts = cli.parse_args()
    if opts.prepare:
        prepare(opts.stop >= 2024)
    if opts.train:
        train(opts.start, opts.stop, opts.tasks, opts.threads)
