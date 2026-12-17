"""Compare families using adjoining parameter values. A lone maximum cannot qualify."""

import argparse
import numpy as np
import pandas as pd

from . import campaign as cp
from .data import OUT


def smooth(s, axis, w):
    return (
        np.tensordot(s, w.T, axes=(axis, 0)).swapaxes(-1, axis)
        if axis == s.ndim - 2
        else np.moveaxis(np.tensordot(s, w.T, axes=(axis, 0)), -1, axis)
    )


def weights(n):
    v = np.arange(n)
    gap = abs(v[:, None] - v)
    w = np.where(gap == 0, 1, np.where(gap == 1, 0.8, 0))
    return (w / w.sum(axis=1, keepdims=True)).astype(np.float32)


def exit_weights():
    h = np.log([e[0] for e in cp.EXITS])
    d = abs(h[:, None] - h)
    w = np.exp(-2.4 * d)
    w[d > 1.15] = 0
    return (w / w.sum(axis=1, keepdims=True)).astype(np.float32)


def smooth_grid(s):
    # Local averages include changes in the limit, holding period, exit type and diversification.
    a = smooth(s, 4, exit_weights())
    b = smooth(a, 3, weights(len(cp.CAPS)))
    c = smooth(b, 2, weights(len(cp.SLOTS)))
    return a, b, c


def robust_score(g):
    key = cp.F
    s = g[..., key["score"]]
    z = np.clip(s, -0.6, 1.0)
    a, b, c = smooth_grid(z)
    avg = 0.10 * z + 0.10 * a + 0.20 * b + 0.60 * c
    risk = (g[..., key["dd"]] > 0.33) | (g[..., key["ann"]] < 0.025) | (g[..., key["n"]] < 90)
    bad_years = (g[..., 12:16] < -0.03).sum(axis=-1)
    noise = np.sqrt(np.maximum(0.0, smooth_grid(z * z)[-1] - c * c))
    score = avg - 0.40 * noise
    score -= 0.35 * np.maximum(0, z - c - 0.08)
    score[risk | (bad_years > 1) | (g[..., 20:24].min(axis=-1) < 6)] = -9.0
    return score, c, noise


def table(name):
    info, grid = cp.load(name)
    rows = []
    for start in range(0, len(grid), 32):
        block = grid[start : start + 32]
        robust, local, std = robust_score(block)
        # Keep one stable observation per rank, gate and order-count region.
        for i in range(len(block)):
            for portfolio, slice_k in enumerate((slice(0, 1), slice(1, None))):
                z = robust[i, :, slice_k]
                best = z.reshape(len(z), -1).argmax(axis=1)
                k, c, h = np.unravel_index(best, z.shape[1:])
                for j in range(len(z)):
                    p = (i, j, int(k[j]) + portfolio, int(c[j]), int(h[j]))
                    if robust[p] <= -5:
                        continue
                    rank = start + i
                    q = (rank, *p[1:])
                    spec = cp.spec(info, q)
                    row = dict(
                        family=name,
                        i=rank,
                        j=j,
                        k=p[2],
                        c=p[3],
                        h=p[4],
                        mask=spec["rank"][0],
                        signal=spec["rank"][1],
                        gate=spec["gate"],
                        slots=spec["slots"],
                        bid=spec["cap"],
                        sell="/".join(map(str, spec["exit"])),
                        robust=robust[p],
                        local=local[p],
                        dispersion=std[p],
                    )
                    row.update(zip(cp.FIELDS, block[p]))
                    rows.append(row)
    result = pd.DataFrame(rows).sort_values("robust", ascending=False, kind="stable")
    if len(result):
        result["wr"] = result.w / result.n
        result["capital"] = np.expm1(result.ann.astype(float) * 4)
    return result


def report(name):
    r = table(name)
    dest = OUT / "campaign" / name
    r.to_csv(dest / "stable.csv", index=False, float_format="%.8g")
    print(len(r), "candidates", flush=True)
    for n in [1, 2]:
        a = r[(r.slots == 1) if n == 1 else (r.slots > 1)]
        print(
            a.drop_duplicates(["mask", "signal"])
            .head(8)[
                "mask signal gate slots bid sell robust local score ann dd n wr y0 y1 y2 y3".split()
            ]
            .round(3)
            .to_string(index=False)
        )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("name")
    report(cli.parse_args().name)
