"""Small multi-task networks fitted on expanding years. Numpy export for reproducible forecasts."""

from __future__ import annotations

import argparse
from time import perf_counter
import gc

import numpy as np

from engine.a21337_factors import COLUMNS, MARKET
from .data import OUT, END, DEV, tape, read, put, digest
from . import execution as ex, factors, learn

FOLDER = OUT / "continuous/neural"
TARGETS = ((0, 1), (0, 3), (-200, 1), (200, 2), (0, 5))
NAMES = ("net", "win", "safe", "all")
PARAMS = {"wide": (1907, False, 6), "light": (817, True, 6), "wide2": (239, False, 5)}
SCALE_CAP = 5.0


def labels(a, valid, cut, i, j):
    """Only matured label rows have weights. Non-fills contribute solely to unconditional targets."""
    q = ex.quotes(a)
    short = ex.Quotes(*[f[:cut] for f in q[:-1]], min(q.exact, cut))
    target = np.zeros((len(i), len(TARGETS), len(NAMES)), np.float32)
    weight = np.zeros_like(target)
    ends = []
    for t, (cap, hold) in enumerate(TARGETS):
        y, stamp = ex.forward(short, valid[:cut], cap, hold, ex.DAY)
        done = stamp > 0
        ok = done & np.isfinite(y)
        fixed = np.where(ok, np.clip(y, -16, 16), 0.0)
        mean = np.sum(fixed, axis=1) / np.maximum(ok.sum(axis=1), 1)
        adj = (fixed[i, j] - 0.8 * mean[i]).astype(np.float32)
        cost = 3.2 * np.sqrt(hold)
        r = fixed[i, j]
        target[:, t, 0] = np.tanh(adj / cost)
        target[:, t, 1] = (r > 1.0e-6) * 1.0 - 0.5
        target[:, t, 2] = 0.12 - (r < -1.25 * cost) * 1.0
        target[:, t, 3] = np.where(ok[i, j], np.tanh(adj / cost), 0.0)
        weight[:, t, :3] = ok[i, j, None]
        weight[:, t, 3] = done[i, j]
        ends.append(int(stamp.max()))
    assert max(ends) < cut
    return target.reshape(len(i), -1), weight.reshape(len(i), -1), ends


def inputs(name):
    if not PARAMS[name][1]:
        return np.arange(len(COLUMNS) + len(MARKET), dtype=np.int32)
    keys = {
        "volatility20",
        "down_vol20",
        "gap",
        "vol5",
        "loc",
        "g1",
        "g3",
        "g5",
        "breadth",
        "strength",
        "lead",
        "r1",
        "r3",
        "r5",
        "ma5",
        "ma20",
        "body",
        "mean_rev",
        "gap_sd20",
        "upper_shadow",
        "lower_shadow",
        "down_lock",
        "up_lock",
        "hit_down",
        "hit_up",
        "gap_prev",
        "span_ratio",
        "turn_ratio",
        "vol_ratio",
        "loc_prev",
        "ret60",
        "vol_prev",
        "gdiff5",
        "lag1",
        "lag2",
        "n",
    }
    return np.asarray([k for k, c in enumerate(COLUMNS) if c.startswith("rank_") or c in keys], np.int32)


def gather(x, m, i, j, cols):
    batch = x[i - 60, j]
    return np.ascontiguousarray(np.column_stack((batch, m[i].astype(np.float32)))[:, cols])


def transform(raw, median, scale):
    z = (raw - median) / scale
    z = np.arcsinh(z)
    z[~np.isfinite(z)] = 0.0
    return np.clip(z, -SCALE_CAP, SCALE_CAP)


def evaluate(params, x):
    h = x
    for k in range(3):
        h = h @ params[f"w{k}"].T + params[f"b{k}"]
        if k < 2:
            h = h / (1.0 + np.exp(-np.clip(h, -40.0, 40.0)))
    return h.reshape(len(x), len(TARGETS), len(NAMES))


def fit(a, x, m, valid, year, name, nt):
    import torch
    from torch import nn

    torch.set_num_threads(nt)
    seed, small, epochs = PARAMS[name]
    torch.manual_seed(seed)
    torch.use_deterministic_algorithms(True)
    rng = np.random.default_rng(seed)
    cut, s, e = learn.bounds(a, year)
    home = FOLDER / str(year) / name
    home.mkdir(parents=True, exist_ok=True)
    note = home / "note.json"
    if note.exists():
        z = read(note)
        assert z["risk_revision"] == a.risk_revision
        assert z["params"] == list(PARAMS[name]) and z["cut"] == a.days[cut - 1]
        assert z["scores"] == digest(home / "scores.npy") and z["model"] == digest(home / "model.npz")
        print("reuse", year, name, flush=True)
        return
    start = perf_counter()
    i, j = np.nonzero(valid[learn.START : cut - 2])
    i += learn.START
    # Estimate robust scale with training-only features. Validation statistics are never fed back.
    cols = inputs(name)
    sub = rng.choice(len(i), min(len(i), 100000), replace=False)
    sample = gather(x, m, i[sub], j[sub], cols)
    q1, median, q3 = np.nanpercentile(sample, [25, 50, 75], axis=0).astype(np.float32)
    assert np.isfinite(median).all()
    scale = np.where((q3 - q1) > 1e-6, (q3 - q1) * 0.75, 1.0).astype(np.float32)
    yd, wd, ends = labels(a, valid, cut, i, j)
    yt = torch.from_numpy(yd)
    weight = torch.from_numpy(wd)
    inputs_t = np.empty((len(i), len(cols)), np.float32)
    for k in range(0, len(i), 50000):
        z = slice(k, min(k + 50000, len(i)))
        inputs_t[z] = transform(gather(x, m, i[z], j[z], cols), median, scale)
    X = torch.from_numpy(inputs_t)
    mid = 64 if small else 112
    model = nn.Sequential(
        nn.Linear(len(cols), mid),
        nn.SiLU(),
        nn.Dropout(0.22),
        nn.Linear(mid, 48),
        nn.SiLU(),
        nn.Dropout(0.12),
        nn.Linear(48, yd.shape[1]),
    )
    opt = torch.optim.AdamW(model.parameters(), lr=0.003, weight_decay=0.02)
    print(
        "train",
        year,
        name,
        X.shape,
        len(i),
        a.days[max(ends)],
        round(perf_counter() - start, 1),
        flush=True,
    )
    for epoch in range(epochs):
        if epoch >= epochs - 2:
            opt.param_groups[0]["lr"] *= 0.4
        for b in torch.randperm(len(i)).split(6144):
            opt.zero_grad(set_to_none=True)
            pred = model(X[b])
            loss = ((pred - yt[b]).square() * weight[b]).mean()
            loss.backward()
            opt.step()
        print(
            "epoch",
            epoch + 1,
            round(float(loss.detach()), 6),
            round(perf_counter() - start, 1),
            flush=True,
        )
    del X, inputs_t, yt, yd, wd, weight
    model.eval()
    bundle = {"cols": cols, "median": median, "scale": scale}
    for k, layer in enumerate((model[0], model[3], model[6])):
        bundle[f"w{k}"] = layer.weight.detach().numpy()
        bundle[f"b{k}"] = layer.bias.detach().numpy()
    np.savez(home / "model.npz", **bundle)
    check = transform(sample[:1024], median, scale)
    with torch.no_grad():
        reference = model(torch.from_numpy(check)).numpy()
    assert np.allclose(reference, evaluate(bundle, check).reshape(reference.shape), atol=1e-5)
    # Compact output: four horizons/labels averaged by the intended economic objective.
    out = np.full((e - s, len(a.codes), 8), np.nan, np.float32)
    for u in range(s, e, 20):
        z, w = np.nonzero(valid[u : min(u + 20, e)])
        raw = gather(x, m, u + z, w, cols)
        p = evaluate(bundle, transform(raw, median, scale))
        out[z + u - s, w, :4] = p.mean(axis=1)
        out[z + u - s, w, 4] = p[:, 0, 0]
        out[z + u - s, w, 5] = p[:, 1, 0]
        out[z + u - s, w, 6] = p[:, 2, 0]
        out[z + u - s, w, 7] = p[:, 0, 1]
    assert np.array_equal(np.isfinite(out).all(axis=2), valid[s:e])
    np.save(home / "scores.npy", out)
    put(
        note,
        dict(
            params=PARAMS[name],
            cut=str(a.days[cut - 1]),
            first=learn.forecast_day(a, year, s),
            latest_label=str(a.days[max(ends)]),
            end=str(a.days[e - 1]) if e > s else None,
            scores=digest(home / "scores.npy"),
            model=digest(home / "model.npz"),
            targets=TARGETS,
            tags=NAMES,
            inputs=COLUMNS + MARKET,
            seed=seed,
            source=digest(__file__),
            risk_revision=a.risk_revision,
            duration=round(perf_counter() - start, 1),
        ),
    )
    print("complete", year, name, round(perf_counter() - start, 1), flush=True)


def predictions(a, name, start=2020):
    out = np.full((a.n, len(a.codes), 8), np.nan, np.float32)
    for year in range(start, int(a.days[-1][:4]) + 1):
        home = FOLDER / str(year) / name
        z = read(home / "note.json")
        assert z["risk_revision"] == a.risk_revision
        _, s, e = learn.bounds(a, year)
        assert a.days[s] == z["first"] > z["cut"] >= z["latest_label"]
        assert z["scores"] == digest(home / "scores.npy")
        out[s:e] = np.load(home / "scores.npy", mmap_mode="r")
    return out


def run(start, stop, names, threads):
    a = tape(END if stop >= 2024 else DEV)
    x, m = factors.get(a), factors.daily(a)
    valid = learn.eligible(a)
    for name in names:
        for year in range(start, stop + 1):
            fit(a, x, m, valid, year, name, threads)
            gc.collect()


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--start", type=int, default=2020)
    cli.add_argument("--stop", type=int, default=2023)
    cli.add_argument("--models", nargs="+", choices=list(PARAMS), default=list(PARAMS))
    cli.add_argument("--threads", type=int, default=7)
    opts = cli.parse_args()
    run(opts.start, opts.stop, opts.models, opts.threads)
