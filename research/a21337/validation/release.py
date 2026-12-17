"""Package the one sealed candidate. Never write the active folder from a research command."""

from __future__ import annotations

import hashlib
import argparse
import numpy as np
from engine import a21337_predict as predict
from . import controls, evidence, factors, flow, learn, lock, pack
from .data import OUT, END, STORE, tape, read, put, digest

DEST = OUT / "release"
YEARS = (2026, 2027)


def verify_next(path, checksum):
    """Numerical comparison on pre-release feature rows only. There are no 2027 test returns."""
    import lightgbm as lgb

    a = tape(END)
    v = predict.load(path, checksum)
    assert v["metadata"]["year"] == 2027
    x = factors.get(a, lo=a.n - 10)
    f = np.load(flow.VALUES / "later/values.npy", mmap_mode="r")[-10:]
    valid = learn.eligible(a)[-10:]
    ok = valid & flow.fields.availability(f, a.valid[-10:])
    z = x[ok]
    extra = f[ok]
    raw = np.column_stack((z, extra))
    result = {}
    for name, info in v["metadata"]["models"].items():
        home = pack.source(name, 2027)
        meta = read(home / "provenance.json")
        assert meta["day"] == "20270101" and meta["cut"] == END and meta["last"] is None
        assert meta["latest_label"] <= END and meta["scores"] == digest(
            home / "scores.npy"
        )
        assert len(np.load(home / "scores.npy", allow_pickle=False)) == 0
        model = lgb.Booster(model_file=str(home / "tree.txt"))
        y0 = model.predict(raw, num_threads=6)
        if name == "flow_mneg":
            y0 = -y0
        y1 = predict.forecast(v, name, z, additional=extra)
        assert len(y1) > 20000 and np.array_equal(y0.astype(np.float32), y1)
        result[name] = dict(
            n=len(y1), max_abs=float(np.max(abs(y0 - y1))), float32_mismatches=0
        )
    put(DEST / "preflight_2027.json", result)
    return result


def ledger():
    from . import reconcile, offers

    a = offers.proxy(tape(END))
    r, p, g, _, _ = lock.use(a)
    result = {}
    for start in (evidence.TRIAL, evidence.COMMON, evidence.FIRST):
        result[start] = reconcile.replay(
            a,
            p[:1],
            g[None],
            evidence.route(r),
            start,
            END,
            offer=r["ask"],
            mode=evidence.MODE,
        )
        print(start, result[start], flush=True)
    put(evidence.DEST / "ledger.json", result)


def model_file(names, year):
    path = DEST / f"limit_{year}.npz"
    sig = pack.export(names, year, path)
    bundle = predict.load(path, sig)
    models = bundle["metadata"]["models"]
    risk = read(STORE / "continuity.json")["checksum"]
    for key, item in models.items():
        meta = read(pack.source(key, year) / "provenance.json")
        assert meta["risk_revision"] == risk
        assert not item["market"] and item["extra"] == len(flow.COLUMNS)
        assert item["sign"] == (-1 if key == "flow_mneg" else 1)
        assert item["binary"] == (key in ("flow_mneg", "flow_w100"))
        assert item["train_until"] < str(year) + "0101" <= item["forecast_from"]
        if year < 2024:
            assert (
                read(lock.FILE)["annual_models"][str(year)][key]["hash"]
                == meta["model"]
            )
    return path, sig, bundle


def build():
    sealed = lock.verified()
    assert sealed["selection_id"] == 1408
    test = evidence.DEST / evidence.TRIAL
    verdict = read(test / "controls/decision.json")
    assert verdict == controls.accept(
        read(test / "report.json"), read(test / "controls/execution.json")
    )
    assert (
        verdict["passed"] == all(verdict["checks"].values())
        and len(verdict["checks"]) == 9
    )
    years = {}
    for year in YEARS:
        path, sig, bundle = model_file(sealed["models"], year)
        if year == 2027:
            verify_next(path, sig)
        else:
            assert read(OUT / "exports" / str(year) / "parity.json")["sha256"] == sig
        years[str(year)] = dict(sha256=sig, models=bundle["metadata"]["models"])
    record = dict(
        profile="a21337_limit_v3",
        effective="20261217",
        freeze=digest(lock.FILE),
        selection_id=sealed["selection_id"],
        policy=sealed["decision"],
        models=sealed["models"],
        years=years,
        approved=verdict["passed"],
        checks=verdict["checks"],
    )
    path = DEST / "release.json"
    put(path, record)
    print(
        "release",
        hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
        verdict,
        flush=True,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--ledger", action="store_true")
    cli.add_argument("--build", action="store_true")
    args = cli.parse_args()
    if args.ledger:
        ledger()
    if args.build:
        build()
