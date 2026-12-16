"""财报未单列时才用主营业务原文。市值、简介、股价表现不能替代概念内分项收入名次。"""

import argparse
import re
from unittest.mock import patch

import numpy as np
import pandas as pd

from . import audit, design, events, extensions, halt, peers, replay, summarize, themes
from .settings import OUT, check, require

MODE = "joint_fused"
ROOT = OUT / "integrated"
METH = ("财报主营", "分项收入领先", "主营原文补证")
# 以语境判别，不按收益、日期或股票代码设置白名单。
AMBIGUOUS = {
    "期货概念": r"期货(?:业务)?许可|期货公司提供中间|期货交易风险|期货投资收益",
    "芯片概念": r"(?:太阳能|光伏)电池芯片|集成电路贸易",
    "水利": r"中水利用|再生水利用|废水利用|雨水利用",
    "旅游概念": r"旅游项目投资|旅游、.{0,18}的投资|旅游餐饮|旅游地产",
    "煤炭概念": r"以煤炭为原材|煤炭综合采掘机械|煤矿自动化|煤矿设备",
    "动物疫苗": r"兽用生物制品(?!疫苗)",
    "氢能源": r"风光储氢",
    "光伏概念": r"广泛应用于.{0,28}光伏",
    "新能源汽车": r"主要应用于新能源汽车行业",
    "物联网": r"基于物联网和|等物联网领域",
    "高端装备": r"其他高端装备领域",
    "煤化工概念": r"服务于.{0,18}煤化工|煤化工是以煤为",
    "5G": r"5G通信的广泛应用",
    "安防": r"电磁安防",
    "创新药": r"(?<!创)新药研发",
    "特钢概念": r"特种钢丝绳",
}


def invalid(name, text):
    if not text:
        return "无主营原文"
    if re.search(
        r"为.{0,12}等行业提供|[、，,]等多个领域|等领域。公司为|证券期货业务许可证|客户名单|仅参股",
        text,
    ):
        return "仅客户、应用行业或经营资质"
    if name in AMBIGUOUS and re.search(AMBIGUOUS[name], text):
        return "词义不确定或间接提及"
    return ""


def eligible(ratio, leader, profile):
    main = ratio >= 0.10
    lead = ~main & leader
    supplement = np.isnan(ratio) & profile & ~leader
    return main, lead, supplement


def connect(book):
    d = pd.read_parquet(OUT / f"joint_edges_{book}.parquet")
    d = d[d.link].copy()
    e = pd.read_csv(OUT / "business_excerpts.csv", keep_default_na=False)
    e = e[e.main_kw.ne("")].copy()
    e["exclusion"] = [
        invalid(name, text) for name, text in zip(e.name, e.main_text, strict=True)
    ]
    if book == "base":
        replay.persist(
            ROOT,
            "text_review",
            e[["k", "name", "code", "main_kw", "main_text", "exclusion"]],
        )
    d = d.merge(
        e[["code", "k", "main_kw", "main_text", "exclusion"]],
        on=["code", "k", "main_kw"],
        how="left",
        validate="many_to_one",
    )
    require(d.direct.eq(d.main_text.notna()).all(), "主营缺原文")
    rank = pd.read_parquet(OUT / "financial_ranks.parquet").drop(columns="concept")
    x = d.merge(rank, on=["rid", "code", "k"], how="left", validate="one_to_one")
    # 有对应已公开分项时不允许用文本绕开 10% 和龙头排名。
    valid_text = x.direct & x.exclusion.eq("")
    main, leader, supp = eligible(
        x.ratio.to_numpy(), x.is_front.eq(True).to_numpy(), valid_text.to_numpy()
    )
    x["direct"] = main | supp
    x["leader"] = x["leading"] = leader
    x["qualified"] = x["match"] = main | leader | supp
    x["method"] = np.select((main, leader, supp), METH, default="")
    x["main_kw"] = np.where(main, x.hit, np.where(supp, x.main_kw, ""))
    x["intro_kw"] = np.where(leader, x.hit, "")
    x["main_text"] = np.where(supp, x.main_text, "")
    x["profile_before"] = valid_text
    x = x[x.match].copy()
    q = themes.pick(x, "replace")
    keep = [
        "direct",
        "leading",
        "qualified",
        "cap_rank",
        "max_rank",
        "other_n",
        "other",
        "wave",
        "age",
        "role",
        "link",
        "method",
        "main_text",
        "period",
        "announced",
        "actual_date",
        "company_sales",
        "bz_sales",
        "bz_item",
        "sales_rank",
        "sales_cut",
        "comparables",
        "ratio",
        "hit",
    ]
    q = (
        q.reset_index()
        .join(x.set_index(["rid", "k"])[keep], on=["rid", "k"], validate="one_to_one")
        .set_index("rid")
    )
    dates = pd.read_parquet(OUT / "universe.parquet", columns=["day"]).day.reindex(
        q.index
    )
    require(
        (
            (q.method.eq(METH[2]) & q.main_text.ne("") & q.ratio.isna())
            | (q.method.ne(METH[2]) & (q.announced < dates))
        ).all(),
        "补证或披露日异常",
    )
    require(
        q.link.all() and q.age.between(1, 120).all() and q.other_n.ge(1).all(),
        "补证同群不符",
    )
    require(
        (~q.leading | (q.sales_rank.le(q.sales_cut) & q.comparables.ge(5))).all(),
        "非主营缺收入排名",
    )
    old = pd.read_parquet(OUT / f"chosen_{book}_joint_fin.parquet")
    require(old.index.isin(q.index).all(), "补证丢失已有合格信号")
    q.to_parquet(OUT / f"chosen_{book}_{MODE}.parquet")
    return dict(
        book=book,
        signals=len(q),
        increased=len(q) - len(old),
        changed=int(q.loc[old.index].k.ne(old.k).sum()),
        **q.method.value_counts().to_dict(),
    )


def annotate(x, orders):
    fields = [
        "method",
        "main_text",
        "period",
        "announced",
        "actual_date",
        "company_sales",
        "bz_sales",
        "bz_item",
        "sales_rank",
        "sales_cut",
        "comparables",
        "ratio",
        "hit",
    ]
    table = x.df[["day", "code", "k", *fields]].rename(columns={"day": "signal"})
    if orders.empty:
        return orders
    out = orders.drop(columns=["evidence", "cap_rank", "max_rank", "intro_kw"]).merge(
        table, on=["signal", "code", "k"], how="left", validate="one_to_one"
    )
    require(
        out.method.isin(METH).all()
        and (out.other != out.code).all()
        and out.age.between(1, 120).all(),
        "补证逐笔未对齐",
    )
    return out.rename(columns={"method": "evidence"})


def verify(x, folder, b, s, baseline=False):
    h, orders = audit.trace(x, b, s, direct=baseline)
    vals, nav = summarize.evaluate(x, np.asarray([b]), np.asarray([s]), daily=True)
    audit.verify_summary(vals[0], h, orders)
    require(np.allclose(h.nav, nav[0], atol=1.0e-9, rtol=0), "补证净值不符")
    o = annotate(x, orders)
    replay.persist(folder, "nav", h)
    replay.persist(folder, "orders", o)
    replay.persist(folder, "periods", audit.slices(h, o).reset_index())
    info = dict(**audit.summary(h, o), **halt.stopped(h, o))
    for k in METH:
        info[k] = int(o[o.net.notna()].evidence.eq(k).sum()) if not o.empty else 0
    return info


def fixed():
    stats = [connect(book) for book in peers.BOOKS]
    replay.persist(ROOT, "coverage", pd.DataFrame(stats))
    a = events.assets()
    events.with_book(a, "base")
    x = events.tape(a, MODE)
    _, d = audit.direct_decisions(x)
    replay.persist(ROOT, "candidates", d)
    report = verify(x, ROOT, design.BUY0, design.SELL0, True)
    v = pd.DataFrame(
        [dict(mode=MODE, candidates=len(d), signal_days=d.day.nunique(), **report)]
    )
    replay.persist(ROOT, "fixed", v)
    print(pd.DataFrame(stats).to_string(index=False), flush=True)
    print(v.to_string(index=False), flush=True)


def validate(a, b, s, stage):
    x = events.tape(a, MODE, stock=True)
    if stage == "gpu":
        best = pd.read_csv(OUT / f"by_strategy/{MODE}/verified.csv")
    else:
        best = pd.read_csv(ROOT / f"grids/strategy_base_{MODE}/winners.csv")
    bids, sids = summarize.parameters(best, b, s)
    rows = []
    for j, r in enumerate(best.itertuples()):
        data = verify(x, ROOT / stage / r.choice, bids[j], sids[j])
        require(
            all(
                abs(data[k] - getattr(r, k)) < 1e-9 for k in ("equity", "dd", "n", "w")
            ),
            "补证极值不符",
        )
        rows.append(
            dict(
                choice=r.choice,
                **{
                    k: getattr(r, k)
                    for k in ("stock_id", "buy_id", "sell_id", "train", "screen")
                },
                **data,
            )
        )
    replay.persist(ROOT, stage + "_winners", pd.DataFrame(rows))


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("task", choices=("fixed", "cpu", "gpu"))
    opt = cli.parse_args()
    check()
    ROOT.mkdir(exist_ok=True, parents=True)
    if opt.task == "fixed":
        fixed()
        return
    a = events.assets()
    b, s = design.grid("strategy")
    baseline = pd.read_csv(OUT / "fixed.csv").set_index("mode").loc["online"]
    with patch.object(extensions, "ROOT", ROOT / "grids"):
        if opt.task == "gpu":
            extensions.gpu(a, [MODE])
        else:
            for book in ("quick", "long", "base"):
                events.with_book(a, book)
                extensions.compact(a, MODE, b, s, baseline)
        validate(a, b, s, opt.task)


if __name__ == "__main__":
    main()
