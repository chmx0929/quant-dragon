#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A21337 个股层分项计数（落盘）：选股漏斗每层剩余/剔除股票数、个位数候选代码与分支判断。

口径（顺序漏斗；两支互为备选，分别从 C2 起算）：
  S1  base -> allowed -> overnight（eligibility.csv；overnight 为晨间剔除数）
  C1  323业务概念归属股票：forward/eligible（k>=0 且未风险剔除，含概念/同群归属；不含概念走势筛选）
  C1S 强同群/业务证据同伴：C1 且 supports>0（至少1名有业务归属支持的同概念同伴；非本人财报）
  C2  业务证据覆盖股票：C1S & (verified==1 或 sources>=1)
  S19 超跌修复：技术初筛 → 证据 → 强同群 → 排序/候选（selected expert=259）
  S20 放量启动：技术初筛 → 证据 → 强同群 → 排序/候选（selected expert=62）
  分支：decisions/plan 的 advance（有效样本上涨家数占比）≥50% 为超跌修复，否则放量启动；恰好50%走修复
  最终候选：decisions.csv A21337
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "artifacts/p01_business_replacement_20261215/discovery/reviewed/gross/strict/guarded/relearn/tapes/decisions/witness/history/anchors/accounts/extension/results"
FWD = ROOT / "artifacts/p01_business_replacement_20261215/discovery/reviewed/gross/strict/forward"
LIVE = ROOT / "data/live/a21337"


def _codes(rows):
    return sorted({str(x) for x in rows if str(x)})


def compute(day: str) -> dict:
    e = pd.read_csv(ART / day / "emotion.csv", dtype={"day": str})
    q = e[e.day.astype(str) == day]
    t_idx = int(q.iloc[0]["t"]) if len(q) else None
    score = int(q.iloc[0]["score"]) if len(q) else None
    limit_up = int(q.iloc[0]["count"]) if len(q) else None
    market_gate = bool(score is not None and limit_up is not None and score >= 50 and limit_up >= 80)
    up = int(q.iloc[0]["up"]) if len(q) and "up" in q.columns else None
    down = int(q.iloc[0]["down"]) if len(q) and "down" in q.columns else None
    out = dict(day=day, t=t_idx, score=score, limit_up=limit_up, market_gate=market_gate, up=up, down=down, advance=None, branch=None,
               base=None, allowed=None, overnight=None, s1m_removed=None, c1=None, c2=None,
               s19_tech=None, s19_evidence=None, s19_strong=None, s19_candidates=None,
               s20_tech=None, s20_evidence=None, s20_strong=None, s20_candidates=None,
               final=None, eligible_rows=None)
    # pool counts
    ef = ART / day / "eligibility.csv"
    if ef.exists():
        ee = pd.read_csv(ef, dtype={"day": str})
        ee = ee[ee.day.astype(str) == day]
        if len(ee):
            out["base"] = int(ee.iloc[0]["base"])
            out["allowed"] = int(ee.iloc[0]["allowed"])
            out["s1m_removed"] = int(ee.iloc[0]["overnight"])
            out["overnight"] = int(ee.iloc[0]["allowed"]) - int(ee.iloc[0]["overnight"])
    # panel code map
    codes = []
    bp = FWD / day / "bounds.npz"
    if bp.exists():
        z = np.load(bp, allow_pickle=True)
        if "codes" in z.files:
            codes = [str(x) for x in z["codes"]]
    def j2c(j):
        j = int(j)
        return codes[j] if 0 <= j < len(codes) else str(j)
    # selected candidates / final
    sel = pd.read_csv(ART / day / "selected.csv")
    cand1 = []; cand2 = []
    if t_idx is not None and len(sel):
        s = sel[sel.t == t_idx]
        cand1 = _codes(j2c(j) for j in s[s.expert == 259].j if int(j) >= 0)
        cand2 = _codes(j2c(j) for j in s[s.expert == 62].j if int(j) >= 0)
        out["s19_candidates"] = int((s.expert == 259).sum())
        out["s20_candidates"] = int((s.expert == 62).sum())
    dec = pd.read_csv(ART / day / "decisions.csv", dtype={"day": str})
    d = dec[(dec.algo.astype(str) == "A21337") & (dec.day.astype(str) == day)]
    final_code = ""
    if len(d):
        v = d.iloc[0].get("code")
        final_code = "" if pd.isna(v) else str(v).strip()
        out["final"] = 1 if final_code else 0
        av = d.iloc[0].get("advance")
        if not pd.isna(av):
            out["advance"] = float(av)
            out["branch"] = "超跌修复" if float(av) >= 0.5 else "放量启动"
    if out["branch"] is None:
        out["branch"] = "放量启动"
    # stock sets from forward artifacts
    fdir = FWD / day
    ep = fdir / "eligible.parquet"
    if not ep.exists() or t_idx is None:
        out["c1"] = out["c2"] = 0
        out["fwd_available"] = False
        return out
    aps = sorted(fdir.glob("attribution_*.parquet"))
    if not aps:
        aps = sorted((ART / day).glob("attribution_*.parquet"))
    ap = aps[-1] if aps else fdir / "attribution_1423.parquet"
    el = pd.read_parquet(ep)
    el = el[el.t == t_idx].copy()
    if ap.exists():
        at = pd.read_parquet(ap)
        at = at[at.t == t_idx][["t", "j", "k", "supports", "sources"]].drop_duplicates(["t", "j"])
        el = el.merge(at, on=["t", "j"], how="left")
    else:
        el["k"] = -1; el["supports"] = 0; el["sources"] = 0
    for c in ["k", "supports", "sources", "verified", "strong", "r1", "body", "location", "amount", "mv", "price", "weak", "c_r5", "c_ma20", "companions", "participation", "ma10", "vol10"]:
        if c in el.columns:
            el[c] = pd.to_numeric(el[c], errors="coerce").fillna(0.0)
    el["code"] = [codes[int(j)] if 0 <= int(j) < len(codes) else "" for j in el.j]
    el["agree"] = ((el["k"] >= 0) & (el["supports"] > 0)).astype(bool)
    ev = (el["verified"] == 1) | (el["sources"] >= 1)
    allc = _codes(el.code)
    c1 = el[el.agree].copy()
    c2 = c1[ev.loc[c1.index]].copy()
    tech1 = (
        (c2.r1 > 0) & (c2.body >= 0) & (c2.location > 0.55)
        & (c2.amount >= 0.7) & (c2.mv <= 800) & (c2.price > 2.0) & (c2.weak == 0)
        & (c2.c_r5 >= 3.0) & (c2.c_ma20 > 0) & c2.agree
    )
    tech2 = (
        (c2.r1 > 5.6) & (c2.r1 < 9.8) & (c2.amount >= 1.0) & (c2.price >= 3.0)
        & (c2.companions > 0) & (c2.participation >= 0.5)
        & (c2.price > c2.ma10) & ((c2.amount / c2.vol10.replace(0, np.nan)) > 1.75)
    )
    c1c = allc; c1sc = _codes(c1.code); c2c = _codes(c2.code)
    t1 = c2[tech1].copy(); t2 = c2[tech2].copy()
    e1 = t1[(t1.verified == 1) | (t1.sources >= 1)].copy(); e2 = t2[(t2.verified == 1) | (t2.sources >= 1)].copy()
    s1 = e1[e1.strong == 1].copy(); s2 = e2[e2.strong == 1].copy()
    c1code = _codes(t1.code); c2code = _codes(t2.code)
    e1code = _codes(e1.code); e2code = _codes(e2.code)
    s1code = _codes(s1.code); s2code = _codes(s2.code)
    out.update(
        c1=len(c1c), c1s=len(c1sc), c2=len(c2c), eligible_rows=int(len(el)),
        s19_tech=len(c1code), s19_evidence=len(e1code), s19_strong=len(s1code),
        s20_tech=len(c2code), s20_evidence=len(e2code), s20_strong=len(s2code),
    )
    # codes for remaining/removed (only persisted when small; full lists kept for audit)
    out["codes"] = dict(
        s1m_removed=[], c1_removed=[], c1=c1c, c1s=c1sc, c1s_removed=sorted(set(c1c) - set(c1sc)),
        c2_removed=sorted(set(c1sc) - set(c2c)), c2=c2c,
        s19_tech_removed=sorted(set(c2c) - set(c1code)), s19_tech=c1code,
        s19_evidence_removed=sorted(set(c1code) - set(e1code)), s19_evidence=e1code,
        s19_strong_removed=sorted(set(e1code) - set(s1code)), s19_strong=s1code,
        s19_candidates=cand1, s19_candidates_removed=sorted(set(s1code) - set(cand1)),
        s20_tech_removed=sorted(set(c2c) - set(c2code)), s20_tech=c2code,
        s20_evidence_removed=sorted(set(c2code) - set(e2code)), s20_evidence=e2code,
        s20_strong_removed=sorted(set(e2code) - set(s2code)), s20_strong=s2code,
        s20_candidates=cand2, s20_candidates_removed=sorted(set(s2code) - set(cand2)),
        final=[final_code] if final_code else [], final_removed=sorted((set(cand1) | set(cand2)) - ({final_code} if final_code else set())),
    )
    out["fwd_available"] = True
    return out


def save(day: str, counts: dict) -> None:
    LIVE.mkdir(parents=True, exist_ok=True)
    (LIVE / ("funnel_counts_" + day + ".json")).write_text(json.dumps(counts, ensure_ascii=False, indent=2) + chr(10), encoding="utf-8")
    adir = ART / day
    if adir.exists():
        (adir / "funnel_counts.json").write_text(json.dumps(counts, ensure_ascii=False, indent=2) + chr(10), encoding="utf-8")


def main():
    import sys
    day = sys.argv[1] if len(sys.argv) > 1 else "20261216"
    c = compute(day)
    save(day, c)
    print(json.dumps(c, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
