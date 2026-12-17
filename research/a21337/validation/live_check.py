"""Rebuild every recent decision with the production engine and compare the ten ranks."""

from __future__ import annotations

import argparse
import numpy as np

from . import causal, evidence, independent, lock, release
from .data import END, OUT, tape, put, digest, read


def evaluate(start="20220101", step=1):
    from . import locked_rank as selection, incumbent
    from ..tuned2026 import model as original

    a = tape(END)
    recipe, p, g, _, _ = lock.use(a)
    assert (
        recipe == lock.verified()["decision"]
        and g[a.days >= start].all()
        and recipe["gate"] == "all"
    )
    orig, opened, prior = incumbent.inputs(a)
    previous_errors = []
    audit = causal.Audit(a)
    bundles = {}
    errors = []
    inspected = 0
    populated = 0
    labels = lock.verified()["models"]
    assert list(selection.MODELS) == labels
    result = {}
    for year in range(int(start[:4]), 2027):
        path, checksum, bundle = release.model_file(labels, year)
        if year == 2026:
            assert (
                digest(path)
                == read(release.DEST / "release.json")["years"]["2026"]["sha256"]
            )
        bundles[str(year)] = bundle
        result[year] = dict(sha256=checksum, days=0, populated=0)

    def observer(data, t, panel, hist, z, market, eligible, codepos):
        nonlocal inspected, populated
        year = data.days[t][:4]
        _, values = audit.observe(data, t, panel, hist, z, market, eligible, codepos)
        row = a.market.iloc[t]
        leg, active = original.branch(
            {**panel.market, "sentiment": int(row.score), "limit_up": int(row["count"])}
        )
        j = (
            original.rank(panel.features, a.eligible[t, codepos], leg)[0]
            if active
            else -1
        )
        global_rank = codepos[j] if j >= 0 else -1
        if (
            global_rank != orig[0, t, 0]
            or active != opened[0, t]
            or leg.hold != prior[0, t, 4]
        ):
            previous_errors.append((data.days[t], global_rank, orig[0, t, 0]))
        picked, score, parts, (ok, group, fine) = selection.rank(
            z, values, panel.valid, eligible, bundles[year]
        )
        assert np.isfinite(score[ok]).all() and not np.any(ok & ~eligible)
        truth = p[0, t]
        expected = truth[truth >= 0]
        actual = codepos[picked]
        if not np.array_equal(expected, actual):
            errors.append(
                dict(
                    day=data.days[t],
                    expected=data.codes[expected].tolist(),
                    actual=data.codes[actual].tolist(),
                )
            )
        inspected += len(expected)
        populated += bool(len(picked))
        bucket = result[int(year)]
        bucket["days"] += 1
        bucket["populated"] += int(len(picked) > 0)

    price = independent.audit(step, start, END, supplement=True, callback=observer)
    groups = audit.report()
    report = dict(
        first=start,
        step=step,
        freeze=digest(lock.FILE),
        checked=inspected,
        previous_count=len(previous_errors),
        previous_examples=previous_errors[:10],
        populated=populated,
        count=len(errors),
        errors=errors[:10],
        years=result,
        prices=price,
        groups=groups,
    )
    put(OUT / f"reconstruction_{start}_{step}.json", report)
    print(report, flush=True)
    assert (
        not previous_errors
        and not errors
        and not groups["peers"]
        and not groups["flow"]
    )
    assert not price["universe_mismatches"] and not price["feature_mismatches"]


def numeric():
    """Check original LightGBM scores against the exported trees for every eligible stock-day."""
    from engine import a21337_predict as predict
    from . import factors, flow, learn, pack

    a = tape(END)
    names = lock.verified()["models"]
    x = factors.get(a)
    f = flow.get(a)
    valid = flow.eligible(a, f)
    result = {}
    for year in range(2020, 2027):
        _, s, e = learn.bounds(a, year)
        file = OUT / "exports" / str(year) / "verify.npz"
        sig = pack.export(names, year, file)
        bundle = predict.load(file, sig)
        scores = {}
        for name in names:
            expected = np.load(pack.source(name, year) / "scores.npy", mmap_mode="r")
            trace = read(pack.source(name, year) / "provenance.json")
            assert trace["scores"] == digest(pack.source(name, year) / "scores.npy")
            assert trace["cut"] < trace["day"] == a.days[s]
            assert np.array_equal(np.isfinite(expected), valid[s:e])
            n = 0
            errors = 0
            for t in range(s, e):
                ok = valid[t]
                if not ok.any():
                    continue
                answer = predict.forecast(
                    bundle, name, x[t - 60, ok], additional=f[t - 60, ok]
                )
                errors += int((answer != expected[t - s, ok]).sum())
                n += len(answer)
            scores[name] = dict(n=n, unequal=errors)
            assert errors == 0, (year, name, errors)
        result[year] = dict(models=scores, step=1, sha256=sig, size=file.stat().st_size)
        put(file.parent / "parity.json", result[year])
        print(year, scores, flush=True)
    put(evidence.DEST / "equality.json", result)


if __name__ == "__main__":
    cl = argparse.ArgumentParser()
    cl.add_argument("--numeric", action="store_true")
    cl.add_argument("--start", default="20220101")
    cl.add_argument("--step", type=int, default=1)
    args = cl.parse_args()
    if args.numeric:
        numeric()
    else:
        evaluate(args.start, args.step)
