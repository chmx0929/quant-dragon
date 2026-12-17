"""Export fixed, non-executable model weights and compare to original training-library scores."""

from __future__ import annotations

import argparse
import json

import numpy as np

from engine import a21337_predict as predict
from engine.a21337_factors import COLUMNS, MARKET
from . import learn, discount, neural, flow, factors
from .data import OUT, DEV, END, tape, digest, read, put


def arrays(tree):
    if tree.get("average_output") or tree["num_class"] != 1:
        raise ValueError("only additive scalar scores are supported")
    root, features, values, children, missing = [], [], [], [], []

    def visit(t):
        p = len(features)
        if "leaf_value" in t:
            features.append(-1)
            values.append(t["leaf_value"])
            children.append([-1, -1])
            missing.append(0)
        else:
            assert t["decision_type"] == "<=" and t["missing_type"] in ("None", "NaN")
            features.append(t["split_feature"])
            values.append(t["threshold"])
            missing.append((1 if t["default_left"] else -1) if t["missing_type"] == "NaN" else 0)
            children.append([-1, -1])
            left = visit(t["left_child"])
            right = visit(t["right_child"])
            children[p] = [left, right]
        return p

    for item in tree["tree_info"]:
        root.append(visit(item["tree_structure"]))
    return dict(
        roots=np.array(root, np.int32),
        split=np.array(features, np.int32),
        value=np.array(values, np.float64),
        next=np.array(children, np.int32),
        missing=np.array(missing, np.int8),
    )


def source(name, year):
    if name.startswith("flow_"):
        return flow.ROOT / str(year) / name[5:]
    if name in neural.PARAMS:
        return neural.FOLDER / str(year) / name
    if name in learn.TASKS:
        return learn.MODEL / str(year) / name
    if name in discount.EXPERIMENTS:
        return discount.ROOT / str(year) / name
    raise ValueError(name)


def export(names, year, destination):
    import lightgbm as lgb

    specs = {}
    store = {}
    for key in sorted(set(names)):
        home = source(key, year)
        if key in neural.PARAMS:
            meta = read(home / "note.json")
            path = home / "model.npz"
            assert meta["inputs"] == COLUMNS + MARKET
            with np.load(path, allow_pickle=False) as data:
                items = {k: data[k] for k in data.files}
            info = dict(kind="mlp", size=len(meta["inputs"]), market=True, extra=0)
            first = meta["first"]
        else:
            meta = read(home / "provenance.json")
            path = home / "tree.txt"
            tree = lgb.Booster(model_file=str(path)).dump_model()
            items = arrays(tree)
            binary = tree["objective"].startswith("binary")
            assert tree["objective"] == "regression" or tree["objective"] == "binary sigmoid:1"
            data = meta.get("task", meta.get("spec"))
            sign = -1 if data[2] in ("tail", "down") else 1
            extended = flow.COLUMNS if key.startswith("flow_") else []
            context = len(meta["columns"]) > len(COLUMNS) + len(extended)
            assert (
                meta["columns"]
                == tree["feature_names"]
                == COLUMNS + extended + (["mkt_" + k for k in MARKET] if context else [])
            )
            info = dict(
                kind="tree",
                size=len(meta["columns"]),
                market=context,
                extra=len(extended),
                sign=sign,
                binary=binary,
            )
            first = meta["day"]
        assert digest(path) == meta["model"]
        assert meta["latest_label"] <= meta["cut"] < first and first[:4] == str(year)
        specs[key] = dict(
            **info,
            train_until=meta["cut"],
            label_until=meta["latest_label"],
            forecast_from=first,
            model_sha256=meta["model"],
        )
        for k, v in items.items():
            store[key + "__" + k] = v
    description = dict(format=1, base=COLUMNS, market_fields=MARKET, models=specs, year=year)
    store["description"] = json.dumps(description, sort_keys=True, ensure_ascii=False)
    destination.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(destination, **store)
    return digest(destination)


def verify(names, year=2023, step=5):
    if year > 2026:
        raise ValueError("use release.verify_next for a year with no realized forecasts")
    a = tape(END if year > 2023 else DEV)
    path = OUT / "exports" / str(year) / "verify.npz"
    fingerprint = export(names, year, path)
    bundle = predict.load(path, fingerprint)
    x = factors.get(a)
    m = factors.daily(a)
    ok = learn.eligible(a)
    _, s, e = learn.bounds(a, year)
    f = flow.get(a) if any(k.startswith("flow_") for k in names) else None
    acceptable = flow.eligible(a, f) if f is not None else None
    scores = {}
    for name in names:
        q = np.load(source(name, year) / "scores.npy", mmap_mode="r")
        error = 0.0
        count = 0
        for t in range(s, e, step):
            mask = acceptable[t] if name.startswith("flow_") else ok[t]
            populated = np.isfinite(q[t - s])
            if populated.ndim == 2:
                populated = populated.all(axis=1)
            assert np.array_equal(mask, populated)
            if not mask.any():
                continue
            z = f[t - 60, mask] if name.startswith("flow_") else None
            result = predict.forecast(bundle, name, x[t - 60, mask], m[t], z)
            recorded = q[t - s, mask]
            diff = float(np.max(abs(result - recorded)))
            assert np.allclose(result, recorded, rtol=1.0e-6, atol=2.0e-6), (name, a.days[t], diff)
            error = max(error, diff)
            count += len(result)
        scores[name] = dict(max_abs=error, n=count)
    put(
        path.parent / "parity.json",
        dict(models=scores, step=step, sha256=fingerprint, size=path.stat().st_size),
    )
    print(scores, flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--year", type=int, default=2023)
    cli.add_argument("--step", type=int, default=5)
    cli.add_argument("--names", nargs="+", default=list(learn.TASKS) + list(neural.PARAMS))
    args = cli.parse_args()
    verify(args.names, args.year, args.step)
