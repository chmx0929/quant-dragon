#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A21337 分类层原型：先按资金同群（价格波段）分组，再用业务概念/业务ETF/期货命名。

思路：
  1. 同群分类：用 forward/<day>/links.json 的价格波段（latest wave per stock）把主板股票分组；
     没有波段的极少数股票单独成组（singleton），保证全覆盖。
  2. 命名：对每个同群组，按成员投票选业务概念、业务ETF、期货、行业名称；组内名称优先，
     个股继承组名（同群对齐）；没有专属业务ETF的行业不强行套宽基/风格ETF。
  3. 本脚本只做研究分类原型，不修改 a21337 的选股、计划或飞书表。
"""
from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "artifacts/p01_business_replacement_20261215"
FWD = ART / "discovery/reviewed/gross/strict/forward"
LIVE = ROOT / "data/live/a21337"

# 无专属业务 ETF 的细行业，按业务相近的现有业务/行业 ETF 兜底；仍不覆盖的留空，不调用宽基/风格/地域 ETF。
ETF_FALLBACK = {
    "普钢": "515210.SH", "特钢": "515210.SH", "钢加工": "515210.SH",
    "铝": "512400.SH", "铜": "512400.SH", "铅锌": "512400.SH", "小金属": "512400.SH", "黄金": "512400.SH",
    "水泥": "159745.SZ", "玻璃": "159745.SZ", "其他建材": "159745.SZ", "矿物制品": "159745.SZ",
    "化纤": "159870.SZ", "橡胶": "159870.SZ", "日用化工": "159870.SZ", "农药化肥": "159870.SZ", "染料涂料": "159870.SZ",
    "石油加工": "159697.SZ", "石油贸易": "159697.SZ",
    "汽车整车": "159888.SZ", "汽车服务": "159888.SZ", "摩托车": "159888.SZ",
    "种植业": "159825.SZ", "饲料": "159825.SZ", "渔业": "159825.SZ", "林业": "159825.SZ", "农业综合": "159825.SZ",
    "乳制品": "515170.SH", "啤酒": "515170.SH", "软饮料": "515170.SH", "红黄酒": "512690.SH",
    "水务": "159611.SZ", "电信运营": "515880.SH", "船舶": "512660.SH",
    "多元金融": "159842.SZ", "机床制造": "560280.SH", "农用机械": "560280.SH", "纺织机械": "560280.SH",
    "化工机械": "560280.SH", "轻工机械": "560280.SH",
    "旅游景点": "159766.SZ", "酒店餐饮": "159766.SZ", "园区开发": "512200.SH", "房产服务": "512200.SH",
    "电器连锁": "159730.SZ",
}

# 业务对应的期货名称（仅命名；仓库目前没有期货行情，不参与趋势/回测）。
FUTURES = {
    "黄金": "沪金", "铜": "沪铜", "铝": "沪铝", "铅锌": "沪铅/沪锌", "小金属": "沪锡/碳酸锂",
    "普钢": "螺纹钢/热卷", "特钢": "螺纹钢", "钢加工": "螺纹钢", "焦炭加工": "焦炭",
    "煤炭开采": "动力煤/焦煤", "石油开采": "原油", "石油加工": "原油/燃料油", "石油贸易": "原油",
    "化工原料": "PTA/甲醇", "化纤": "PTA/乙二醇", "橡胶": "天然橡胶", "塑料": "聚乙烯/聚丙烯",
    "农药化肥": "尿素", "种植业": "玉米/豆粕", "农业综合": "玉米/豆粕", "饲料": "豆粕/玉米",
    "造纸": "纸浆", "纺织": "棉花/棉纱", "玻璃": "玻璃", "水运": "集运指数(欧线)",
}


def _top(counter):
    if not counter:
        return None, 0
    value, count = counter.most_common(1)[0]
    return value, int(count)


def label_group(members: dict, etf_names: dict, futures: dict, concepts: dict, industries: dict) -> dict:
    """members: code -> {concepts, etf, futures, industry}；按成员投票生成组标签。"""
    n = max(1, len(members))
    cc, ec, fc, ic = collections.Counter(), collections.Counter(), collections.Counter(), collections.Counter()
    for info in members.values():
        for x in set(info.get("concepts") or []):
            cc[x] += 1
        if info.get("etf"):
            ec[info["etf"]] += 1
        if info.get("futures"):
            fc[info["futures"]] += 1
        if info.get("industry"):
            ic[info["industry"]] += 1
    concept, cn = _top(cc)
    etf, en = _top(ec)
    future, fn = _top(fc)
    industry, inn = _top(ic)
    candidates = []
    if concept:
        candidates.append(("概念", concept, cn / n))
    if etf:
        candidates.append(("ETF", etf, en / n))
    if future:
        candidates.append(("期货", future, fn / n))
    if industry:
        candidates.append(("行业", industry, inn / n))
    order = {"ETF": 0, "概念": 1, "期货": 2, "行业": 3}
    if candidates:
        # 同群对齐：选成员支持率最高的标签；同率时业务ETF > 概念 > 期货 > 行业。
        primary = max(candidates, key=lambda x: (round(x[2], 6), -order[x[0]]))
    else:
        primary = ("未命名", "未命名", 0.0)
    ptype, pname, _ = primary
    # 组名纳入主标签（始终保留）以及有足够同群支持的副标签（至少 20% 成员或 1 只）；
    # 避免把偶然出现的期货/概念硬拼进同群名称。
    support_floor = max(1, int(np.ceil(0.20 * n)))
    triples = [("概念", concept, cn), ("ETF", etf, en), ("期货", future, fn)]
    chosen = []
    for typ, name, count in triples:
        if not name:
            continue
        if count >= support_floor or (typ == ptype and name == pname):
            chosen.append((typ, name, count))
    chosen.sort(key=lambda x: (0 if (x[0], x[1]) == (ptype, pname) else 1, -x[2]))
    parts = [t + ":" + v for t, v, _ in chosen]
    if not parts:
        parts.append("行业:" + (industry or "未命名"))
    class_name = "｜".join(parts)
    aligned = 0
    for info in members.values():
        if ptype == "概念" and pname in (info.get("concepts") or []):
            aligned += 1
        elif ptype == "ETF" and info.get("etf") == pname:
            aligned += 1
        elif ptype == "期货" and info.get("futures") == pname:
            aligned += 1
        elif ptype == "行业" and info.get("industry") == pname:
            aligned += 1
    return {
        "size": len(members),
        "class_name": class_name,
        "primary_type": ptype,
        "primary_name": pname,
        "concept": concept,
        "concept_support": cn,
        "etf": etf,
        "etf_support": en,
        "futures": future,
        "futures_support": fn,
        "industry": industry,
        "industry_support": inn,
        "aligned_members": aligned,
        "aligned_ratio": round(aligned / n, 4),
        "label_counts": {
            "concept": dict(cc.most_common(5)),
            "etf": dict(ec.most_common(5)),
            "futures": dict(fc.most_common(5)),
            "industry": dict(ic.most_common(5)),
        },
        "members": sorted(members),
    }


def build(day: str = "20261216") -> dict:
    fdir = FWD / day
    art = ART / "discovery/reviewed/gross/strict/guarded/relearn/tapes/decisions/witness/history/anchors/accounts/extension/results" / day
    z = np.load(fdir / "bounds.npz", allow_pickle=True)
    codes = [str(x) for x in z["codes"]]
    at = pd.read_parquet(fdir / "attribution_1423.parquet")
    emo = pd.read_csv(art / "emotion.csv", dtype={"day": str})
    t_idx = int(emo[emo.day.astype(str) == day].iloc[0]["t"])
    at = at[at.t == t_idx]
    base = [codes[int(j)] for j in at.j]
    # 同群：latest price wave by (confirmed, start)
    waves = json.loads((fdir / "links.json").read_text(encoding="utf-8"))["values"]
    latest = {}
    for w in waves:
        for j in w["members"]:
            key = (int(w["confirmed"]), int(w["start"]))
            if j not in latest or key > latest[j][0]:
                latest[j] = (key, w)
    # 业务概念（323）
    concepts = pd.read_csv(ART / "concepts.csv")
    cd = set(concepts.code)
    import pickle
    ths = pickle.loads((ROOT / "data/theme_map/ths_members_20261116.pkl").read_bytes())
    stock_concepts = collections.defaultdict(set)
    for code, info in ths.items():
        if code in cd:
            for s in info.get("members", []):
                stock_concepts[s].add(info["name"])
    # 行业、ETF、期货、申万一级
    industry = pickle.loads((ROOT / "research/selection_lab/industry_map.pkl").read_bytes())
    etf = pickle.loads((ROOT / "data/etf/industry_etf.pkl").read_bytes())
    etf_name = {v["code"]: v["name"] for v in etf.values()}
    etf_by_fine = {k: v["code"] for k, v in etf.items()}
    for k, code in ETF_FALLBACK.items():
        etf_by_fine[k] = code
    # 修正常见非业务/错配：黄金商品ETF -> 有色股票ETF；文教休闲 -> 传媒ETF。
    etf_by_fine["文教休闲"] = "512980.SH"
    sw = pickle.loads((ROOT / "data/sw/sw_l1_members.pkl").read_bytes())
    sw_name = {s: info["name"] for info in sw.values() for s in info["codes"]}
    stocks = {}
    for code in base:
        ind = industry.get(code, "")
        etf_code = etf_by_fine.get(ind)
        stocks[code] = {
            "concepts": sorted(stock_concepts.get(code, set())),
            "etf": etf_name.get(etf_code, "") if etf_code else "",
            "futures": FUTURES.get(ind, ""),
            "industry": sw_name.get(code, ""),
            "fine_industry": ind,
        }
    # 分组：base 中在波段的按 wave；不在波段的单独成组（保证全覆盖）
    groups = collections.defaultdict(dict)
    in_wave = 0
    for code in base:
        j = codes.index(code)
        hit = latest.get(j)
        if hit:
            gid = "W" + str(int(hit[1]["wave"]))
            in_wave += 1
        else:
            gid = "S" + code
        groups[gid][code] = stocks[code]
    records = []
    stock_group = {}
    for gid, members in sorted(groups.items()):
        info = label_group(members, etf_name, FUTURES, stock_concepts, sw_name)
        rec = {"group": gid, **info}
        rec["wave"] = int(gid[1:]) if gid.startswith("W") else None
        records.append(rec)
        for code in members:
            stock_group[code] = {
                "group": gid,
                "class_name": info["class_name"],
                "primary_type": info["primary_type"],
                "primary_name": info["primary_name"],
                "own_concepts": stocks[code]["concepts"],
                "own_etf": stocks[code]["etf"],
                "own_futures": stocks[code]["futures"],
                "industry": stocks[code]["industry"],
            }
    # 汇总覆盖
    def cov(field):
        return sum(1 for s in stocks.values() if s.get(field))
    group_sources = collections.Counter(r["primary_type"] for r in records)
    summary = {
        "date": day,
        "method": "price_wave_same_group_then_business_label",
        "base_stocks": len(base),
        "groups": len(records),
        "wave_groups": sum(1 for r in records if r["wave"] is not None),
        "singleton_groups": sum(1 for r in records if r["wave"] is None),
        "stocks_in_wave_groups": in_wave,
        "coverage_all_stocks": len(stock_group) == len(base),
        "stocks_with_concept": cov("concepts"),
        "stocks_with_etf": cov("etf"),
        "stocks_with_futures": cov("futures"),
        "stocks_with_industry": cov("industry"),
        "group_primary_sources": dict(group_sources),
        "group_mean_alignment": round(sum(r["aligned_ratio"] for r in records) / max(1, len(records)), 4),
        "note": "研究分类原型；未接入 a21337 选股、计划或飞书表。期货仅命名，无行情。",
    }
    return {"summary": summary, "groups": records, "stocks": stock_group}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--date", default="20261216")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    data = build(args.date)
    out = Path(args.out) if args.out else (LIVE / ("classification_" + args.date + ".json"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2) + chr(10), encoding="utf-8")
    print(json.dumps(data["summary"], ensure_ascii=False, indent=2))
    print("groups sample:")
    for r in data["groups"][:8]:
        print(r["group"], r["size"], r["class_name"], "align", r["aligned_ratio"])
    print("out", out)


if __name__ == "__main__":
    main()
