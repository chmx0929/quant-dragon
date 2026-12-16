"""按可见的多个期限成交机会比较反弹、放量与收复。所有日内选择均早于次日核验。"""

from time import perf_counter
from types import SimpleNamespace
import numpy as np
import pandas as pd
from . import full_tape as ft, joint_input as ji, line_menu as lm, nested, recipes
from .common import init, dump, digest, table
from ..settings import require

DIR = ft.DIR / "reversals"
BRANCHES = ("difference", "previous", "launch", "line")
EXPERTS = (259, 259, 62, 14)
SALES = (245, 245, 183, 183)
CAPS = (3, 3, 0, 0)
DEFAULT = 5
PRIMARY = 673
SKIP = 678


def periods(stage, z):
    x = z.points
    n = len(x)
    r = x.r1.to_numpy()
    active = np.zeros((4, n), np.int32)
    active[3] = x.rise
    checks = []
    for i, w in enumerate(ft.WIDTHS):
        terms = ft.width(stage, w)
        a = terms.returns - r
        b = terms.yesterday
        difference = a < -8.0
        observed = b < -8.0
        up = (terms.ma > 0) & (terms.old < 4) & (terms.volume > 1.75)
        for j, flag in enumerate((difference, observed, up)):
            active[j, flag] |= 1 << i
        checks.append(
            dict(
                width=w,
                records=n,
                legacy=int(difference.sum()),
                direct=int(observed.sum()),
                both=int((difference & observed).sum()),
                different=int((difference != observed).sum()),
                launch=int(up.sum()),
            )
        )
    return active, pd.DataFrame(checks)


def stocks(z):
    x = z.points
    quality, gates = recipes.filters(x)
    base = x.r1.to_numpy()
    a = (
        (base > 0)
        & (x.body.to_numpy() >= 0)
        & (x.location.to_numpy() > 0.55)
        & quality[:, 2]
        & gates[:, 4]
        & (x.agreed.to_numpy() == 1)
    )
    b = (base > 5.6) & quality[:, 1] & gates[:, 3]
    c = (base > 3.5) & (x.location.to_numpy() > 0.42) & quality[:, 1] & gates[:, 3]
    scores = recipes.ranks(x)
    return np.array([a, a, b, c]), scores[:, [2, 2, 0, 0]].T.copy()


def choices(z, mask, score, allowed, menu):
    ix = np.flatnonzero(allowed & (mask != 0)).astype(np.int32)
    return lm.choose(
        ix,
        z.points.intra.to_numpy(np.int32)[ix],
        mask[ix],
        score[ix],
        menu["mask"].to_numpy(),
        menu.need.to_numpy(),
        len(z.days),
    )


def verify(z, w, risk, branch, idx, mask):
    selected = EXPERTS[branch]
    col = np.where(w.columns == selected)[0][0]
    p, s, *_ = lm.orders(z, idx[:16], mask, True, CAPS[branch], SALES[branch])
    ok = np.array_equal(w.picks[:, risk - 1, col], p) and np.array_equal(
        w.sold[:, risk - 1, col], s
    )
    if not ok:
        i, t = np.where(
            (w.picks[:, risk - 1, col] != p) | (w.sold[:, risk - 1, col] != s)
        )
        print(
            z.stage,
            branch,
            risk,
            len(t),
            [
                (
                    int(a) + 5,
                    z.days[b],
                    p[a, b],
                    w.picks[a, risk - 1, col, b],
                    s[a, b],
                    w.sold[a, risk - 1, col, b],
                )
                for a, b in zip(i[:4], t[:4], strict=True)
            ],
            flush=True,
        )
    require(ok, "单窗提案、卖点与全参数基准不同")
    return p.size


def generate(stage):
    tic = perf_counter()
    root = DIR / stage
    root.mkdir(exist_ok=True, parents=True)
    z = ft.load(stage)
    ref = ji.load(stage == "past")
    require(
        np.array_equal(z.days, ref.days) and np.array_equal(z.codes, ref.codes),
        "股票或日期错位",
    )
    menu = lm.windows()
    x = z.points
    mask, stats = periods(stage, z)
    allowed, ranks = stocks(z)
    table(root / "checks.csv", stats)
    table(root / "menu.csv", menu)
    np.savez_compressed(
        root / "eligibility.npz", features=mask, eligible=allowed, score=ranks
    )
    checks = 0
    files = ["checks.csv", "menu.csv", "eligibility.npz"]
    for branch, name in enumerate(BRANCHES):
        rows = []
        for risk in (1, 2, 3):
            q = allowed[branch] & x["regular" + str(risk)].to_numpy()
            index = choices(z, mask[branch], ranks[branch], q, menu)
            if branch != 1:
                checks += verify(z, ref, risk, branch, index, z.regular[risk - 1])
            p, s, *_ = lm.orders(
                z, index, z.regular[risk - 1], z.market[33], CAPS[branch], SALES[branch]
            )
            rows.append((index, p, s))
            print(
                stage,
                name,
                risk,
                int((q & (mask[branch] != 0)).sum()),
                int((p >= 0).sum()),
                int((s >= 0).sum()),
                round(perf_counter() - tic, 1),
                flush=True,
            )
        filename = name + ".npz"
        np.savez_compressed(
            root / filename,
            **{
                k: np.stack(groups)
                for k, groups in zip(
                    ("ids", "p", "s"), zip(*rows, strict=True), strict=True
                )
            },
        )
        files.append(filename)
    require(checks == len(z.days) * 16 * 9, "未覆盖完整单窗口")
    dump(
        root / "audit.json",
        dict(
            stage=stage,
            checks=checks,
            source=digest(__file__),
            inputs=digest(ft.DIR / stage / "audit.json"),
            files={p: digest(root / p) for p in files},
        ),
    )


def get(stage, branch, risk=2):
    source = DIR / stage
    filename = BRANCHES[branch] + ".npz"
    with np.load(nested.read(source, filename)) as f:
        return SimpleNamespace(**{k: f[k][risk - 1] for k in f.files})


def main():
    init()
    for stage in ("past", "recent"):
        generate(stage)


if __name__ == "__main__":
    main()
