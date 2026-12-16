"""扩窗预测在当日横截面上的组合、排序、过滤和首选。"""

from itertools import product
from time import perf_counter
import argparse
import json
import shutil
import numpy as np
import pandas as pd
from . import machine, learn, plans, panel, recipes, sweep
from .common import dump, digest, table, init
from ..settings import require

MODEL = list(machine.OBJECTIVES)
COMBO = ["组合", "收益组合", "短线组合", "防守组合", "相对组合", "同群加权"]
FORMS = [
    "不限",
    "小阴阳",
    "回落",
    "弱转强",
    "中阳",
    "强阳",
    "防追高",
    "大额",
    "小额",
    "回踩承接",
    "领先",
    "滞涨",
]
VOTES = ["不限", "三日有利", "多期有利", "高胜率", "防大亏", "预测共振"]
THEMES = [
    "只验归属",
    "同伴上行",
    "强群",
    "趋势",
    "回调",
    "同伴未弱",
    "强联动",
    "资金与业务",
]


def signals(f):
    # 百分位只用于同一收盘日，不作跨日标准化。相同值用平均秩。
    ranks = f.groupby("t", sort=False)[MODEL].rank(pct=True).astype("float32")
    mean = ranks.mean(axis=1)
    selection = [
        mean,
        ranks[["fast", "swing", "patient", "balanced"]].mean(axis=1),
        ranks[["fast", "swing", "chance"]].mean(axis=1),
        ranks[["balanced", "downside", "chance"]].mean(axis=1),
        ranks[["excess", "recent", "swing"]].mean(axis=1),
        mean + 0.05 * f.clear + 0.03 * f.verified + 0.02 * f.strong - 0.04 * f.weak,
    ]
    score = np.column_stack([f[k] for k in MODEL] + selection).astype(np.float32)
    one = np.ones(len(f), bool)
    r = f.r1
    indiv = [
        one,
        r.between(-2, 2),
        r < 0,
        r.between(0, 3),
        r.between(3, 6),
        r >= 6,
        r < 5,
        f.amount >= 5,
        f.amount < 3,
        (r < 1) & (f.companions > 0),
        r > f.c_r1 + 1.5,
        r < f.c_r1 - 1.5,
    ]
    votes = [
        one,
        f.swing > 0,
        (f.fast > 0) & (f.swing > 0) & (f.patient > 0),
        ranks.chance >= 0.95,
        (ranks.downside >= 0.80) & (f.balanced > 0),
        (mean >= 0.85) & (f.swing > 0),
    ]
    themes = [
        one,
        (f.companions > 0) & (f.participation >= 0.5),
        f.strong == 1,
        (f.c_r5 > 0) & (f.c_ma20 > 0),
        f.c_r1 < 0,
        (f.weak == 0) & (f.companions >= -0.5),
        f.clear == 1,
        (f.clear == 1) & (f.verified == 1),
    ]
    inputs = [
        np.ascontiguousarray(np.column_stack(x), dtype=np.bool_)
        for x in [indiv, votes, themes]
    ]
    require(np.isfinite(score).all(), "预测排序无效")
    require(
        [x.shape[1] for x in [*inputs, score]]
        == [len(x) for x in [FORMS, VOTES, THEMES, MODEL + COMBO]],
        "预测入口坐标错误",
    )
    return *inputs, score


def create(a, mode, scope, kind, models=32, earliest="20230101"):
    start = perf_counter()
    source = (learn.DIR if kind == "learn" else machine.DIR) / scope / mode
    info = json.loads((source / "status.json").read_bytes())
    require(
        info["models"] == models
        and digest(source / "predictions.parquet") == info["sha256"],
        "扩窗预测文件变化",
    )
    folder = sweep.query(mode, scope, kind)
    folder.mkdir(parents=True, exist_ok=True)
    tags = plans.DIR / scope / mode
    mask = json.loads((tags / "status.json").read_bytes())
    require(
        mask["tags"] == digest(tags / "tags.npz") and mask["pool"] == scope,
        "归属来源不同",
    )
    for file in ["tags.npz", "markets.csv"]:
        shutil.copyfile(tags / file, folder / file)
    f = pd.read_parquet(source / "predictions.parquet", use_threads=False)
    require(not any(c.startswith(("y", "seen")) for c in f), "首选数据混入标签")
    t = f.t.to_numpy(int)
    j = f.j.to_numpy(int)
    require(
        np.all((np.diff(t) > 0) | ((np.diff(t) == 0) & (np.diff(j) > 0)))
        and a.p.days[t.min()] >= earliest,
        "预测未按日期和代码升序",
    )
    require(not getattr(a.risk, scope)[t, j].any(), "预测中有排除股票")
    with np.load(tags / "tags.npz") as z:
        require(np.array_equal(z["theme"][t, j], f.theme.to_numpy()), "预测归属不匹配")
    rules = pd.DataFrame(
        product(FORMS, VOTES, THEMES, MODEL + COMBO),
        columns=["setup", "quality", "concept_gate", "ranking"],
    )
    table(folder / "rules.csv", rules)
    out = np.full((len(rules), a.stop - a.begin), -1, np.int16)
    checks = 0
    nonempty = 0
    for lo in range(a.begin, a.stop, 54):
        hi = min(a.stop, lo + 54)
        sub = slice(*np.searchsorted(t, [lo, hi]))
        if not len(j[sub]):
            continue
        ind, votes, themes, score = signals(f.iloc[sub])
        day, col = t[sub], j[sub]
        order = recipes.select(day, col, ind, votes, themes, score, lo, hi)
        out[:, lo - a.begin : hi - a.begin] = order
        rng = np.random.default_rng(lo + 707)
        for i, d in zip(
            rng.integers(len(rules), size=70),
            rng.integers(lo, hi, size=70),
            strict=True,
        ):
            form, quality, gate, k = np.unravel_index(
                i, (len(FORMS), len(VOTES), len(THEMES), len(MODEL + COMBO))
            )
            ok = (day == d) & ind[:, form] & votes[:, quality] & themes[:, gate]
            expect = col[ok][score[ok, k].argmax()] if ok.any() else -1
            require(expect == order[i, d - lo], "模型首选未通过逐行校验")
            checks += 1
            nonempty += int(expect >= 0)
    require(
        (out[:, : t.min() - a.begin] == -1).all() and (out >= 0).any(),
        "模型首单日期错误",
    )
    tmp = folder / "selected.tmp"
    with tmp.open("wb") as handle:
        np.save(handle, out)
    tmp.replace(folder / "selected.npy")
    record = dict(
        mode=mode,
        pool=scope,
        kind=kind,
        n=len(f),
        days=out.shape[1],
        first=a.p.days[t.min()],
        recipes=len(rules),
        markets=len(recipes.markets(a.market)[0]),
        gaps=len(recipes.GAPS),
        active=int((out >= 0).sum()),
        checked=checks,
        signals=nonempty,
        tags=mask["tags"],
        predictions=info["sha256"],
        sha256=digest(folder / "selected.npy"),
        seconds=perf_counter() - start,
    )
    dump(folder / "status.json", record)
    print(
        mode,
        scope,
        kind,
        len(rules),
        record["active"],
        checks,
        round(record["seconds"], 2),
        flush=True,
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--pool", default="all")
    cli.add_argument("--kind", default="learn", choices=["model", "learn"])
    cli.add_argument(
        "--modes",
        nargs="+",
        default=["priority", "agree", "dynamic"],
        choices=panel.MODES,
    )
    opt = cli.parse_args()
    init()
    a = panel.assets()
    for mode in opt.modes:
        create(a, mode, opt.pool, opt.kind)


if __name__ == "__main__":
    main()
