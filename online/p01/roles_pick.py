"""P01 单仓 12/4/19。收盘筛选无开盘信息，首选被挡后当日不再递补。"""

from __future__ import annotations

from collections import defaultdict
import math

import numpy as np

from config import roles_online as rule, v7
from engine.v7_execution import high_open_cutoff
from engine.v7_rank import rank_key
from engine.v7_universe import stock_name
from . import roles_risk


def above(value, reference):
    """历史前复权锚点会给相等报价引入末位误差。严格大于排除数值等价。"""
    return bool(value > reference and not math.isclose(value, reference, rel_tol=1e-12))


def setup(z, px, a, r, amount):
    """信号日上穿。前一天恰好在均线也允许，均线都不含判断日。"""
    return (
        above(px, z[-7:].mean())
        and not above(z[-1], z[-8:-1].mean())
        and above(px, z[-28:].mean())
        and amount > v7.VOL_B * a[-5:].mean()
        and a[r > 0].sum() >= a[r < 0].sum()
    )


def rise_pass(pct):
    return (pct > rule.PCT_B) & (pct <= rule.PCT_MAX)


def order(candidates):
    """原始 insec 键不取整。避弱先于强组分档，同档沿用 P01 次序。"""
    return sorted(
        (c for c in candidates if not c["peer"]["weak"]),
        key=lambda c: (c["peer"]["strong"], *c["insec"]),
        reverse=True,
    )


LABELS = {
    "S1": "主板当日有真实报价、非 ST/退市且上市满 60 个交易日",
    "S1R": roles_risk.LABEL,
    "S3板块": "逐日行业与量价、非空头",
    "S24": "自板块 250 日窗口低点以来个股涨幅非负",
    "S3概念": "多头市场至少一个多头概念",
    "R1": "剔除弹性组或小弟组走弱的候选",
    "S19": "信号日涨幅 >5.5% 且 ≤9.5%，成交额至少 1 亿元",
    "S20": "市值不超过 800 亿元，前 60 日收盘有效且 MA5>20>60",
    "S22": "放量上穿 MA7，收盘高于 MA28，前 20 日上涨成交额不少于下跌",
    "S26": "最后 30 根分钟线齐全，首尾涨幅 ≤0.75%",
}


def funnel_for(p, day, rec, f, cuts, passed):
    """认领每个剔除项。先完成选股池，再看大盘；大盘拦截时只计未评估数。"""
    universe = len(p.codes)
    stages, left = [], universe
    if "S1" in cuts:
        rows = [
            dict(
                code=c,
                name=stock_name(p.master, c, day),
                sector=f["sector"]["industries"].get(c),
            )
            for c in cuts["S1"]
        ]
        n = left - len(rows)
        stages.append(
            dict(
                stage="S1",
                label=LABELS["S1"],
                enter=left,
                passed=n,
                remain=n,
                cut=len(rows),
                pass_rate=round(100 * n / left, 1) if left else 0,
                codes=rows,
            )
        )
        left = n
    if "S1R" in cuts:
        why = {
            x["code"]: "；".join(x.get("reasons") or [])
            for x in (rec.get("risk") or {}).get("excluded", [])
        }
        rows = [
            dict(
                code=c,
                name=stock_name(p.master, c, day),
                sector=f["sector"]["industries"].get(c),
                reason=why.get(c, ""),
            )
            for c in cuts["S1R"]
        ]
        n = left - len(rows)
        stages.append(
            dict(
                stage="S1R",
                label=LABELS["S1R"],
                enter=left,
                passed=n,
                remain=n,
                cut=len(rows),
                pass_rate=round(100 * n / left, 1) if left else 0,
                codes=rows,
            )
        )
        left = n
    if passed:
        for stage, label in LABELS.items():
            if stage in ("S1", "S1R"):
                continue
            rows = [
                dict(
                    code=c,
                    name=stock_name(p.master, c, day),
                    sector=f["sector"]["industries"].get(c),
                )
                for c in cuts[stage]
            ]
            n = left - len(rows)
            stages.append(
                dict(
                    stage=stage,
                    label=label,
                    enter=left,
                    passed=n,
                    remain=n,
                    cut=len(rows),
                    pass_rate=round(100 * n / left, 1) if left else 0,
                    codes=rows,
                )
            )
            left = n
    survivors = [
        {
            k: c[k]
            for k in (
                "code",
                "name",
                "sector",
                "pct",
                "sector_5d",
                "gain_since_low",
                "amt_yi",
            )
        }
        for c in rec["all_candidates"]
    ]
    unseen = 0 if passed else left
    mode = "full" if passed else "gate_blocked"
    if left != unseen + len(survivors):
        raise ValueError("角色漏斗未能对齐候选")
    return dict(
        date=day,
        market=rec["market"],
        rule_profile=rule.RULE_PROFILE,
        universe=universe,
        params=rule.params_snapshot(),
        stages=stages,
        survivors=survivors,
        mode=mode,
        gates=rec["market_gates"],
        unevaluated=unseen,
        check=dict(accounted=universe - unseen, universe=universe, ok=True, mode=mode),
    )


def choose(m, book, day, *, details=True):
    p, t = m.p, m.p.pos[day]
    f = m.features(day)
    ctx = f["sector"]
    sent_blocked = f["score"] < v7.SENT_BUY_MIN
    limit_blocked = f["count"] < v7.MIN_LIMIT_UP
    passed = not sent_blocked and not limit_blocked
    base, missing, groups = [], [], {}
    peer_weak = 0
    before_peer = 0
    cuts = defaultdict(list)
    quoted = p.available[t]
    if details:
        cuts["S1"] = [p.codes[j] for j in np.flatnonzero(~quoted)]
    rflags = roles_risk.flags(day, p.codes)
    quoted_codes = {p.codes[j] for j in np.flatnonzero(quoted)}
    risk_cut = {c for c in quoted_codes if c in rflags["cuts"]}
    cuts["S1R"] = sorted(risk_cut)
    pool = np.array([j for j in np.flatnonzero(quoted) if p.codes[j] not in risk_cut])
    if passed:
        for j in pool:
            c = p.codes[j]
            sector = ctx["industries"].get(c)
            if sector not in groups:
                groups[sector] = m.sectors.signal(ctx, sector, f["bull"])
            group = groups[sector]
            concepts = f["members"].get(c, [])
            rising = [k for k in concepts if k in f["bullish"]]
            if not group:
                cuts["S3板块"].append(c)
                continue
            ref = p.adj[group["low"], j]
            px = p.adj[t, j]
            if not (np.isfinite(ref) and px >= ref > 0):
                cuts["S24"].append(c)
                continue
            if f["bull"] and not rising:
                cuts["S3概念"].append(c)
                continue
            lock = book.link(day, c)
            peer = book.measure(day, c, lock)
            if peer["weak"]:
                cuts["R1"].append(c)
                peer_weak += 1
                continue
            liquid = rise_pass(np.array([p.pct[t, j]]))[0] and (
                p.amount[t, j] * 1000 >= v7.MIN_AMT
            )
            if not liquid:
                cuts["S19"].append(c)
                continue
            mv = f["mv"].get(c)
            z = p.adj[t - 60 : t, j]
            if not (
                mv
                and 0 < mv <= v7.MAX_MV_YI
                and np.isfinite(z).all()
                and above(z[-5:].mean(), z[-20:].mean())
                and above(z[-20:].mean(), z.mean())
            ):
                cuts["S20"].append(c)
                continue
            a, r = p.amount[t - 20 : t, j], p.pct[t - 20 : t, j]
            if not setup(z, px, a, r, p.amount[t, j]):
                cuts["S22"].append(c)
                continue
            tail = m.tail_pct(day, c)
            if tail is None:
                missing.append(c)
            if tail is None or tail > v7.TAIL30_MAX:
                cuts["S26"].append(c)
                continue
            gain = float(px / ref - 1.0)
            strength = group["strength"]
            pct, close = float(p.pct[t, j]), float(p.close[t, j])
            rank = rank_key(
                v7.RANK, sector_strength=strength, in_sec_pct=pct, gain_since_low=gain
            )
            before_peer += 1
            base.append(
                dict(
                    code=c,
                    name=stock_name(p.master, c, day),
                    sector=sector,
                    type="放量突破",
                    insec=rank,
                    pct=pct,
                    amt_yi=round(float(p.amount[t, j]) / 1e5, 2),
                    mv_yi=round(mv, 2),
                    tail30=tail,
                    gain_since_low=gain,
                    sector_5d=round(strength * 100, 3)
                    if np.isfinite(strength)
                    else None,
                    sector_etf=group["sector_etf"],
                    sector_etf_code=group["sector_etf_code"],
                    concepts=(rising or concepts)[:3],
                    n_bull_concepts=len(rising),
                    signal_close=close,
                    abort_open_above=float(
                        high_open_cutoff(close, rule.ABORT_OPEN_GAP_PCT)
                    ),
                    peer=peer,
                    peer_lock=lock,
                )
            )
    base.sort(key=lambda c: c["insec"], reverse=True)
    rows = order(base)
    gates = [
        dict(label="情绪 ≥40", actual=f["score"], passed=not sent_blocked),
        dict(label="涨停家数 ≥50", actual=f["count"], passed=not limit_blocked),
    ]
    rec = dict(
        date=day,
        market="多头" if f["bull"] else "非多头",
        rule_profile=rule.RULE_PROFILE,
        rule_effective_date=rule.RULE_EFFECTIVE_DATE,
        reference=rule.REFERENCE,
        market_pass=passed,
        market_gates=gates,
        limit_up_count=f["count"],
        limit_up_blocked=limit_blocked,
        sent_score=f["score"],
        sent_blocked=sent_blocked,
        tail30_missing=missing,
        industry_membership=ctx["industry_doc"],
        concept_member_observed=f["stamp"],
        concept_membership=dict(effective=f["stamp"], cutoff=rule.CUTOFF),
        industry_etf=dict(
            mapping_as_of=ctx["etf_doc"], available=ctx["etf_as_of"], cutoff=rule.CUTOFF
        ),
        candidates=rows[:10],
        all_candidates=rows,
        n_candidates=len(rows),
        before_peer=before_peer,
        peer_excluded=peer_weak,
        risk=dict(
            available=rflags["available"],
            as_of=rflags["as_of"],
            window_days=rflags["window"],
            min_ratio=rflags["min_ratio"],
            cut=len(risk_cut),
            excluded=[
                dict(code=c, reasons=rflags["cuts"][c]) for c in sorted(risk_cut)
            ],
        ),
    )
    return rec, (funnel_for(p, day, rec, f, cuts, passed) if details else None), base
