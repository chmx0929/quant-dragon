"""逐日提取去概念及去分类两个宽候选底表，在持仓循环之外用历史价格同群作过滤与排序。"""

from __future__ import annotations

import argparse
import contextlib
import math
import sys
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd

from research.rebuild import topdown_v9, v7_fine_panel
from research.concept_roles.rotation import p01_tape
from research.concept_roles.rotation.common import (
    END,
    OUT,
    TRAIN,
    POOLS,
    panel,
    save,
    read,
    digest,
)
from .capture import DEST, LENGTH, Flags
from . import portfolio, group, study, stress, policy

FOLDER = DEST / "replacement"
MODES = ("no_concept", "market")


class Extended(p01_tape.Lots):
    """所有符合条件的假设持仓均保留逐日卖点标志，不合成跨日的行业名单。"""

    def __init__(self):
        super().__init__()
        self.flags = {}
        self.original = topdown_v9._TrendExit((5, 10, 20), (5, 20, 60), False)

    def opening_orders(self, day):
        self.day = day
        return super().opening_orders(day)

    decide = Flags.decide
    reason = staticmethod(Flags.reason)


def collect(mode, until, *, neutral=False):
    p = panel(until)
    if neutral and mode != "market":
        raise ValueError("剥离低点条件只适用于去行业的独立提取")
    folder = FOLDER / "unrestricted" if neutral else FOLDER
    folder.mkdir(exist_ok=True, parents=True)
    orig = read(OUT / f"lots_{mode}_{until}.json")
    args = orig["args"].copy()
    args[args.index("--pct-b") + 1] = "4.5"
    probe = Extended()
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(sys, "argv", args))
        stack.enter_context(
            patch.object(topdown_v9, "DailyPriceBounds", p01_tape.local_bounds(p))
        )
        if mode == "market":
            panel_type = p01_tape.market_panel(p)
            if neutral:
                # 原内核没有关闭“距板块低点收益非负”的开关。仅在独立提取进程中，
                # 让最低点恒为观察日，故每票相对低点涨幅恒为零。下面强制核对该恒等式，
                # 并丢弃这两列占位排序键。所有真实的群组条件、低点和排序在下一步重建。
                class FloorToday(panel_type):
                    def __init__(self, *args, **kwargs):
                        super().__init__(*args, **kwargs)
                        q = self.quotes["主板等权"]
                        n = len(q["dates"])
                        q["pct"] = np.full(n, -0.01)
                        q["close"] = np.cumprod(1 + q["pct"] / 100)

                panel_type = FloorToday
            stack.enter_context(patch.object(v7_fine_panel, "FinePanel", panel_type))
        if topdown_v9.main(
            candidate_study=probe,
            exit_study=probe,
            holding_rules=Flags.close_at_horizon,
        ):
            raise RuntimeError("候选提取失败")
    rows = probe.rows
    for r in rows:
        if not math.isfinite(r["sector_ret5"]):
            r["sector_ret5"] = None
    if neutral:
        seen = set()
        for r in rows:
            if r["rank"][2] != 0 or r["rank"][1] != -r["pct"]:
                raise ValueError("低点约束未关闭")
            r.update(rank=[0.0, -r["pct"], 0.0], sector_ret5=None, sector="未分组")
            seen.add((r["day"], r["code"]))
        if len(seen) != len(rows) or any(
            (r["day"], r["code"]) not in seen for r in orig["signals"]
        ):
            raise ValueError("去低点后的候选不覆盖原候选或有重复")
    elif [r for r in rows if r["pct"] > 6.0] != orig["signals"]:
        raise ValueError("无法复原原始候选")
    flags = pd.DataFrame(probe.flags.values(), columns=["day", "code", "mask", "hold"])
    path = folder / f"daily_{mode}_{until}.parquet"
    flags.to_parquet(path, index=False)
    save(
        folder / f"{mode}_{until}.json",
        dict(
            **({"sector_floor": "disabled"} if neutral else {}),
            rows=rows,
            source=digest(OUT / f"lots_{mode}_{until}.json"),
            flags=digest(path),
            args=args,
            length=LENGTH,
        ),
    )
    print(mode, until, len(rows), len(flags), flush=True)


def inputs(p, a, reg, mode, *, neutral=False):
    until = p.days[-1]
    folder = FOLDER / "unrestricted" if neutral else FOLDER
    raw = read(folder / f"{mode}_{until}.json")
    path = folder / f"daily_{mode}_{until}.parquet"
    if neutral != (raw.get("sector_floor") == "disabled"):
        raise ValueError("低点约束版本不符")
    if (
        raw["source"] != digest(OUT / f"lots_{mode}_{until}.json")
        or raw["flags"] != digest(path)
        or raw["length"] != LENGTH
    ):
        raise ValueError("候选版本不匹配")
    rows = sorted(raw["rows"], key=lambda v: (v["day"], *[-x for x in v["rank"]]))
    ids = np.array([(p.pos[s["day"]], p.col[s["code"]]) for s in rows], np.int32)
    pct = np.array([s["pct"] for s in rows])
    f = pd.read_parquet(path)
    ix = f.day.map(p.pos).to_numpy(), f.code.map(p.col).to_numpy()
    flags = np.full_like(a.masks, -1)
    flags[ix] = f["mask"]
    check = a.masks[ix] >= 0
    if not np.array_equal(f.hold.to_numpy()[check], a.suppress[ix][check]):
        raise ValueError("同日持有条件不一致")
    suppress = np.zeros_like(a.suppress)
    suppress[ix] = f.hold.to_numpy()
    # 本试验只测 T+1，避免为无效延迟轨迹虚构原内核卖点。
    obs = group.context(p, reg, ids)
    eligible = a.q[ids[:, 0] + 1, ids[:, 1], 4] < 950
    asset = SimpleNamespace(suppress=suppress, masks=flags)
    proto = SimpleNamespace(
        ids=ids,
        p=p,
        reg=reg,
        mode=mode,
        source=reg.source,
        obs=obs,
        pct=pct,
        rows=rows,
        items=(a.q,),
    )
    v = stress.observation(proto)
    weak = stress.weakness(v)
    if not np.array_equal(weak, obs.flags[:, : LENGTH + 1] & policy.WEAK != 0):
        raise ValueError("弱势观测不符")
    if mode == "market":
        flags[flags >= 0] &= 7
    ordinary = stress.tune_exit(proto, asset, np.zeros_like(weak), method=1)
    follow = stress.tune_exit(proto, asset, weak)
    addition = stress.tune_exit(proto, asset, weak, method=1)
    trail = stress.tune_exit(proto, asset, np.zeros_like(weak))
    dates = dict(original=ordinary, weak=follow, addition=addition, trail=trail)
    for key, (cue, _) in dates.items():
        for i in np.flatnonzero(eligible):
            t, j = ids[i]
            if (flags[t + 1 : cue[i] + 1, j] < 0).any() or cue[i] > t + LENGTH:
                raise ValueError("缺失应观察的收盘状态 " + key)
    proto.dates = dates
    proto.raw = raw
    proto.asset = asset
    return proto


def state(x):
    """信号日可回看最近已知成员的历史价格。组内剔除本股，收益和成交额均只取 t 及更早。"""
    p = x.p
    profiles = []
    for i, (t, j) in enumerate(x.ids):
        event, role, _ = x.obs.rel[i]
        empty = dict(
            current=-1.0,
            recent=-1.0,
            above=False,
            nonbear=False,
            volume=False,
            rising=False,
            valid=False,
            active=False,
            core=role > 0,
        )
        if event < 0:
            profiles.append(empty)
            continue
        r = x.reg
        cs = r.cols[event]
        cs = cs[(cs >= 0) & (cs != j)]
        cs = cs[(r.invalid[t, cs] < r.times[event]) & p.available[t, cs]]
        if len(cs) < 4:
            profiles.append(empty)
            continue
        # 用历史成员在信号时能查询到的过去 60 日价格构造等权净值。不把这张表回填到过去交易日。
        valid = p.available[t - 60 : t + 1, cs] & np.isfinite(p.ret[t - 60 : t + 1, cs])
        daily = valid.sum(axis=1)
        if min(daily) < 3:
            profiles.append(empty)
            continue
        ret = np.where(valid, p.ret[t - 60 : t + 1, cs], 0.0).sum(axis=1) / daily
        value = np.cumprod(1 + ret)
        amount = np.where(valid, p.amount[t - 60 : t + 1, cs], 0.0).sum(axis=1)
        ma10, ma30, ma60 = [value[-n - 1 : -1].mean() for n in (10, 30, 60)]
        u = amount[-21:-1][ret[-21:-1] > 0].sum()
        d = amount[-21:-1][ret[-21:-1] < 0].sum()
        profiles.append(
            dict(
                current=ret[-1],
                recent=value[-1] / value[-6] - 1,
                above=value[-1] > value[-8:-1].mean(),
                nonbear=not ma10 < ma30 < ma60,
                volume=u >= d,
                rising=ma10 > ma30 > ma60,
                valid=True,
                active=ma10 > ma30,
                core=role > 0,
            )
        )
    return pd.DataFrame(profiles)


def rank_plans(x, z):
    names = (
        "none",
        "core",
        "same",
        "strong",
        "above",
        "trend",
        "rising",
        "full",
        "core_full",
    )
    gates = (
        np.ones(len(z), bool),
        z.core,
        z.valid,
        z.current >= 0.01,
        z.above,
        z.nonbear & z.above,
        z.rising,
        z.nonbear & z.above & z.volume,
        z.core & z.nonbear & z.above & z.volume,
    )
    for low, high, cut in [
        (6.0, 999.0, 950),
        (6.0, 9.5, 300),
        (5.5, 9.5, 300),
        (5.0, 9.5, 300),
    ]:
        allowed = (x.pct > low) & (x.pct <= high)
        for gate, pass_ in zip(names, gates):
            for k in ("baseline", "current", "recent", "core"):
                score = z[k] if k != "baseline" else np.zeros(len(z))
                plan = np.full(len(x.p.days), -1, np.int32)
                # 同档保留本来顺序。先排好再按日只采纳一只。
                sel = np.flatnonzero(allowed & np.asarray(pass_))
                ids = sel[np.argsort(-np.asarray(score, float)[sel], kind="stable")]
                t = x.ids[ids, 0]
                days, first = np.unique(t, return_index=True)
                plan[days] = ids[first]
                yield dict(low=low, high=high, gate=gate, rank=k, cap=cut), plan


def compare():
    study.check_lock()
    rows = []
    proof = []
    p = panel(END)
    pc = panel(TRAIN)
    a = portfolio.make_inputs(p, END)
    short = portfolio.make_inputs(pc, TRAIN)
    for src in POOLS:
        reg = group.registry(p, src)
        rc = group.registry(pc, src)
        for mode in MODES:
            x = inputs(p, a, reg, mode)
            y = inputs(pc, short, rc, mode)
            if x.rows[: len(y.ids)] != y.rows:
                raise ValueError("截断信号有变化")
            z = state(x)
            pd.testing.assert_frame_equal(
                z.iloc[: len(y.ids)], state(y), check_exact=True
            )
            for key in x.dates:
                if not np.array_equal(
                    np.minimum(x.dates[key][0][: len(y.ids)], len(pc.days)),
                    y.dates[key][0],
                ):
                    raise ValueError(f"截断退出有变化 {mode} {src} {key}")
            truth = study.grid(mode, src)
            for params, plan in rank_plans(x, z):
                for exit_, dates in x.dates.items():
                    metrics = stress.evaluate(x, plan, dates, params["cap"])
                    if (
                        params["low"] == 6.0
                        and params["rank"] == "baseline"
                        and params["gate"] == "none"
                    ):
                        sell = {"original": 0, "weak": 19, "addition": 8, "trail": 39}[
                            exit_
                        ]
                        buy = 0 if params["cap"] == 950 else 25
                        row = truth.query("pool==0 and buy==@buy and sell==@sell").iloc[
                            0
                        ]
                        if any(
                            abs(row[k] - v) > 1e-9
                            for k, v in metrics.items()
                            if k in row
                        ):
                            raise ValueError(
                                f"重复设置不一致 {mode} {src} {buy} {sell}"
                            )
                    rows.append(
                        dict(mode=mode, source=src, exit=exit_, **params, **metrics)
                    )
            proof.append(
                dict(
                    mode=mode,
                    source=src,
                    prefix=len(y.ids),
                    all=len(x.ids),
                    success=True,
                )
            )
            print(proof[-1], flush=True)
    pd.DataFrame(rows).to_csv(
        FOLDER / "comparison.csv", encoding="utf-8-sig", index=False
    )
    save(FOLDER / "proof.json", proof)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=(*MODES, "compare"))
    parser.add_argument("--until", choices=(END, TRAIN), default=END)
    parser.add_argument(
        "--neutral", action="store_true", help="为独立群组重建提取未套用板块低点的候选"
    )
    opt = parser.parse_args()
    if opt.action == "compare":
        compare()
    else:
        collect(opt.action, opt.until, neutral=opt.neutral)
