#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A21337 个股层分项计数：从当日 forward/eligible + attribution + selected/decisions 计算并落盘。

口径（分层统计，不是逐条件串联）：
  S19 技术 = 超跌修复技术初筛（r1>0、body>=0、location>0.55、量价市值、c_r5/c_ma20、agree）
  S19 证据 = 技术 ∩ (verified 或 sources>=1)
  S19 强同群 = 技术 ∩ strong
  S19 候选 = selected.csv 中 expert=259 的当日候选数
  S20 技术 = 放量启动技术初筛（r1 5.6–9.8、成交额/股价、同伴、price>ma10、amount/vol10>1.75）
  S20 证据/强同群 = 同口径
  S20 候选 = selected.csv 中 expert=62 的当日候选数
  final = decisions.csv 当日 A21337 是否有候选
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "artifacts/p01_business_replacement_20261215/discovery/reviewed/gross/strict/guarded/relearn/tapes/decisions/witness/history/anchors/accounts/extension/results"
FWD = ROOT / "artifacts/p01_business_replacement_20261215/discovery/reviewed/gross/strict/forward"
LIVE = ROOT / "data/live/a21337"


def compute(day: str) -> dict:
    e = pd.read_csv(ART / day / "emotion.csv", dtype={"day": str})
    q = e[e.day.astype(str) == day]
    t_idx = int(q.iloc[0]["t"]) if len(q) else None
    out = dict(day=day, t=t_idx, s19_tech=None, s19_evidence=None, s19_strong=None, s19_candidates=None,
               s20_tech=None, s20_evidence=None, s20_strong=None, s20_candidates=None, final=None)
    sel = pd.read_csv(ART / day / "selected.csv")
    if t_idx is not None and len(sel):
        s = sel[sel.t == t_idx]
        out["s19_candidates"] = int((s.expert == 259).sum())
        out["s20_candidates"] = int((s.expert == 62).sum())
    dec = pd.read_csv(ART / day / "decisions.csv", dtype={"day": str})
    d = dec[(dec.algo.astype(str) == "A21337") & (dec.day.astype(str) == day)]
    if len(d):
        out["final"] = 1 if not pd.isna(d.iloc[0].get("code")) and str(d.iloc[0].get("code")).strip() else 0
    fdir = FWD / day
    ep = fdir / "eligible.parquet"
    aps = sorted(fdir.glob("attribution_*.parquet"))
    ap = aps[-1] if aps else fdir / "attribution_1423.parquet"
    if not ep.exists():
        return out
    el = pd.read_parquet(ep)
    el = el[el.t == t_idx].copy()
    if ap.exists():
        at = pd.read_parquet(ap)
        at = at[at.t == t_idx][["t", "j", "k", "supports", "sources"]].copy()
        at = at.drop_duplicates(["t", "j"])
        el = el.merge(at, on=["t", "j"], how="left")
    else:
        el["k"] = -1; el["supports"] = 0; el["sources"] = 0
    el["supports"] = el["supports"].fillna(0); el["sources"] = el["sources"].fillna(0); el["k"] = el["k"].fillna(-1)
    el["agree"] = ((el["k"] >= 0) & (el["supports"] > 0)).astype(int)
    ev = (el["verified"].fillna(0) == 1) | (el["sources"] >= 1)
    for c in ["r1", "body", "location", "amount", "mv", "price", "weak", "c_r5", "c_ma20", "companions", "participation", "ma10", "vol10", "strong", "verified"]:
        el[c] = pd.to_numeric(el[c], errors="coerce").fillna(0.0)
    tech1 = (
        (el.r1 > 0) & (el.body >= 0) & (el.location > 0.55)
        & (el.amount >= 0.7) & (el.mv <= 800) & (el.price > 2.0) & (el.weak == 0)
        & (el.c_r5 >= 3.0) & (el.c_ma20 > 0) & (el.agree == 1)
    )
    tech2 = (
        (el.r1 > 5.6) & (el.r1 < 9.8) & (el.amount >= 1.0) & (el.price >= 3.0)
        & (el.companions > 0) & (el.participation >= 0.5)
        & (el.price > el.ma10) & ((el.amount / el.vol10.replace(0, float("nan"))) > 1.75)
    )
    out["s19_tech"] = int(tech1.sum()); out["s20_tech"] = int(tech2.sum())
    out["s19_evidence"] = int((tech1 & ev).sum()); out["s20_evidence"] = int((tech2 & ev).sum())
    out["s19_strong"] = int((tech1 & (el.strong == 1)).sum()); out["s20_strong"] = int((tech2 & (el.strong == 1)).sum())
    out["eligible_rows"] = int(len(el))
    return out


def save(day: str, counts: dict) -> None:
    LIVE.mkdir(parents=True, exist_ok=True)
    (LIVE / ("funnel_counts_" + day + ".json")).write_text(json.dumps(counts, ensure_ascii=False, indent=2) + chr(10), encoding="utf-8")
    adir = ART / day
    if adir.exists():
        (adir / "funnel_counts.json").write_text(json.dumps(counts, ensure_ascii=False, indent=2) + chr(10), encoding="utf-8")


def main():
    import sys
    day = sys.argv[1] if len(sys.argv) > 1 else "20261215"
    c = compute(day)
    save(day, c)
    print(json.dumps(c, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()