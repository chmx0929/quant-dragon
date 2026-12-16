"""重建排除原始解禁日表之前的盘后候选，用于按公司公告替代供应商回填日期。"""

import argparse
from contextlib import contextmanager
from time import perf_counter
from unittest.mock import patch

import numpy as np
import pandas as pd

from . import (
    issue_runner as run,
    lagged,
    links,
    menu_cases as mc,
    month_shuffle as ms,
    nested,
    nominal,
    panel,
    prior_features as pf,
    recipes,
    relearn as rl,
)
from ..peers import load_panel
from .common import init, table, dump, digest
from ..settings import require

DIR = rl.DIR / "announced"


def baseline(b, early):
    """保持所有既有非解禁限制，用实际历史 ST 与停牌信息构造可交验的底表。"""
    a = b.a
    p = a.p
    if early:
        with np.load(pf.STORE / "exclusions.npz") as f:
            close = f["inquiry"]
        original = pf.load()[0]
    else:
        close = a.risk.prior_case | a.risk.updated_case | a.risk.st
        original = load_panel()[0]
    require(
        np.array_equal(p.days, original.days)
        and np.array_equal(p.codes, original.codes),
        "行情基表错位",
    )
    valid = original.valid.copy()
    del original
    opened = a.risk.open_case
    require(
        not (close & ~a.risk.all).any()
        and not (opened & ~a.risk.morning).any()
        and np.array_equal(p.valid, valid & ~a.risk.morning),
        "既有限制和资格不符",
    )
    return close, opened, valid


def rules(book, modes):
    out = []
    for r in book.itertuples():
        code = r.entry
        code, rank = divmod(code, 8)
        code, theme = divmod(code, 8)
        form, quality = divmod(code, 4)
        out.append((modes.index(r.mode), form, quality, theme, rank, r.market))
    return np.array(out, dtype=np.int32)


def prepare(early):
    tic = perf_counter()
    tag = rl.STAGES[int(not early)]
    output = DIR / "basis" / tag
    with nominal.data(early) as b:
        a = b.a
        close, opened, valid = baseline(b, early)
        modes = ["priority", "agree", "clear", "backed"]
        catalog = rules(b.book, modes)
        known = mc.rows(b)
        extra = []
        with lagged.alternate(a):
            for f, _ in links.blocks(a.p):
                raw = panel.block(a, f)
                t, j = raw.t.to_numpy(), raw.j.to_numpy()
                # 只需补回解禁限制改变后的候选，该表不允许直接交易。
                mask = a.risk.all[t, j] & ~close[t, j]
                new = raw.loc[mask]
                if new.empty:
                    continue
                x = panel.aligned(a, new, "priority", None)
                if x.empty:
                    continue
                keep = new.loc[x.index]
                allowed = np.column_stack([panel.basic(keep, k) for k in modes])
                guard, gate = recipes.filters(x)
                ids, score = mc.members(
                    x.t.to_numpy(),
                    x.j.to_numpy(),
                    allowed,
                    recipes.shapes(x),
                    guard,
                    gate,
                    recipes.ranks(x),
                    catalog,
                    b.tags.gates,
                    a.begin,
                )
                z = pd.DataFrame(ids, columns=["expert", "row", "t", "j"])
                z["rank_value"] = score
                refs = keep.iloc[ids[:, 1]]
                metrics = x.iloc[ids[:, 1]]
                z["quality"] = (
                    metrics.verified
                    + 2 * metrics.clear
                    + 4 * metrics.strong
                    + 8 * metrics.weak
                ).to_numpy(np.uint8)
                for col in [
                    "k",
                    "proof",
                    "clear",
                    "agree",
                    "wave",
                    "rho1",
                    "rho2",
                    "same",
                ]:
                    z[col] = refs[col].to_numpy()
                extra.append(z.drop(columns="row"))
        new = pd.concat(extra, ignore_index=True)
        known["quality"] = b.tags.quality[known.t.to_numpy(), known.j.to_numpy()]
        all_rows = pd.concat([known, new], ignore_index=True)
        all_rows = all_rows.sort_values(
            ["expert", "t", "rank_value", "j"],
            ascending=[True, True, False, True],
            ignore_index=True,
        )
        require(
            not all_rows.duplicated(["expert", "t", "j"]).any()
            and not close[all_rows.t, all_rows.j].any()
            and np.array_equal(mc.route(b, all_rows, a.risk.all), b.picks),
            "候选重建校验错误",
        )
        settings = ms.eligibility(a)
        for risk, (x, _) in enumerate(settings, 1):
            old = nominal.reference(early, risk)[0]
            require(
                np.array_equal(mc.route(b, all_rows, a.risk.all | x), old),
                "三类原始计划未对齐",
            )
        table(output / "proposals.parquet", all_rows)
        np.savez_compressed(
            output / "base.npz",
            close=close,
            open=opened,
            valid=valid,
            days=a.p.days,
            codes=a.p.codes,
        )
        dump(
            output / "audit.json",
            dict(
                rows=len(all_rows),
                original=len(known),
                added=len(new),
                source=digest(__file__),
                files={
                    f: digest(output / f) for f in ["proposals.parquet", "base.npz"]
                },
            ),
        )
        print(
            tag,
            len(all_rows),
            len(known),
            len(new),
            round(perf_counter() - tic, 1),
            flush=True,
        )


@contextmanager
def base(early):
    tag = rl.STAGES[int(not early)]
    src = DIR / "basis" / tag
    with nominal.data(early) as b:
        a = b.a
        b.opening, b.mark = run.prices(b.dates, a.p.codes, b.opening, b.mark)
        oldclose = a.risk.all
        oldopen = a.risk.morning
        with np.load(nested.read(src, "base.npz")) as f:
            require(
                np.array_equal(f["days"], a.p.days)
                and np.array_equal(f["codes"], a.p.codes),
                "基础面板不符",
            )
            close, opened, valid = f["close"], f["open"], f["valid"]
        rows = pd.read_parquet(nested.read(src, "proposals.parquet"))
        require(np.array_equal(mc.route(b, rows, oldclose), b.picks), "旧候选不能再现")
        t = rows.t.to_numpy()
        j = rows.j.to_numpy()
        b.tags.theme[t, j] = rows.k
        b.tags.wave[t, j] = rows.wave
        b.tags.quality[t, j] = rows.quality
        require(np.all((b.tags.quality[t, j] & 3) > 0), "缺少同群或业务证据")
        require((rows.k >= 0).all() and (rows.wave >= 0).all(), "概念归属缺失")
        with (
            patch.object(a.risk, "all", close),
            patch.object(a.risk, "morning", opened),
            patch.object(a.p, "valid", valid & ~opened),
        ):
            yield b, rows, (oldclose, oldopen)


def confirm(early):
    with base(early) as (b, rows, old):
        settings = ms.eligibility(b.a)
        original = [nominal.reference(early, i) for i in (1, 2, 3)]
        p, s, stats = run.changed(b, rows, settings, old, original)
        for i, (pick, sold) in enumerate(original):
            require(
                np.array_equal(p[i], pick) and np.array_equal(s[i], sold),
                "原风险口径复算失败",
            )
        print("checked", early, len(s.ravel()), stats, flush=True)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("task", choices=["build", "check"])
    args = cli.parse_args()
    init()
    for early in (True, False):
        if args.task == "build":
            prepare(early)
        else:
            confirm(early)


if __name__ == "__main__":
    main()
