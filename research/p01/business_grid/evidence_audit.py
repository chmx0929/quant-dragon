"""逐条独立检验确认日、同群、概念成员、分项收入披露及相对名次。"""


import numpy as np
import pandas as pd

from engine.v7_peer import Book
from engine.v7_universe import stock_name
from . import peers, themes, receipts, relevance, fin_universe
from .settings import OUT, check, csv, require, save


def audit_receipts():
    evid = pd.read_parquet(OUT / "financial_evidence.parquet")
    ranked = pd.read_parquet(OUT / "financial_ranks.parquet")
    panel = pd.read_parquet(OUT / "universe.parquet")
    groups = {
        (p, k): [(x.announced, x.bz_sales, x.code) for x in g.itertuples()]
        for (p, k), g in evid.groupby(["period", "k"])
    }
    # 直接按产品或分部原表查回金额及披露日期，另行按日排序。不能借用别的日期或别的概念。
    files = receipts.reports
    for period, r in ranked.groupby("period"):
        raw = pd.concat([pd.read_parquet(files.file(t, period)) for t in ("P", "I")])
        raw.bz_item = raw.bz_item.str.strip()
        members = (
            raw.groupby(["ts_code", "bz_item", "bz_code"]).bz_sales.agg(set).to_dict()
        )
        d = (
            pd.read_parquet(files.file("disclosure", period))
            .set_index("ts_code")
            .actual_date.to_dict()
        )
        inc = pd.read_parquet(files.file("income", period))
        fin = dict()
        for e in inc.itertuples():
            if not isinstance(e.ann_date, str) or not isinstance(e.f_ann_date, str):
                continue
            amount = e.revenue if np.isfinite(e.revenue) else e.total_revenue
            fin.setdefault(e.ts_code, set()).add(
                (max(e.f_ann_date, e.ann_date), amount)
            )
        for row in r.itertuples():
            require(
                panel.at[row.rid, "code"] == row.code
                and panel.at[row.rid, "day"] == row.day
                and row.bz_sales in members[(row.code, row.bz_item, row.bz_code)]
                and row.period == receipts.window(row.day)
                and d[row.code] == row.actual_date
                and row.actual_date <= row.announced < row.day
                and any(
                    a <= row.announced and s == row.company_sales
                    for a, s in fin[row.code]
                ),
                "无法复原分项收入",
            )
            subset = [
                (-amt, code)
                for ann, amt, code in groups[row.period, row.k]
                if ann < row.day
            ]
            subset.sort()
            rank = 1 + subset.index((-row.bz_sales, row.code))
            count = len(subset)
            cutoff = min(3, int(np.ceil(count / 10))) if count >= 5 else 0
            require(
                row.comparables == count
                and row.sales_rank == rank
                and row.sales_cut == cutoff
                and row.is_front == (rank <= cutoff)
                and row.is_main == (row.bz_sales / row.company_sales >= 0.10),
                "财报名次不符",
            )
    return len(ranked)


def selected_modes():
    return [*fin_universe.MODES, *[m for m in relevance.VARIANTS if m != "joint_cap"]]


def book_checks(p, base, book, raw, cm):
    waves = peers.waves_for(p, base, book)
    direct = Book(p, waves)
    cache = {}
    result = []
    bounds = []
    cols = [
        "rid",
        "k",
        "day",
        "code",
        "name",
        "confirmed",
        "wave",
        "age",
        "others",
        "n",
        "role",
    ]
    for mode in selected_modes():
        fin = mode.startswith("joint_fin")
        q = pd.read_parquet(OUT / f"chosen_{book}_{mode}.parquet")
        for row in q.itertuples():
            i = row.Index
            k = int(row.k)
            if (i, k) not in cache:
                t, j, day, code, name = raw[i]
                lock = direct.link(day, code)
                require(
                    lock is not None and code in lock["members"] and code in cm[k],
                    "信号不是同群概念成员",
                )
                start = p.pos[lock["confirmed"]]
                require(
                    0 < t - start <= 120 and p.suitable[start : t + 1, j].all(),
                    "当日或过期行情",
                )
                others = []
                for other in lock["members"]:
                    if other == code or other not in cm[k]:
                        continue
                    z = p.col[other]
                    if (
                        p.available[t, z]
                        and p.bounded[t, z]
                        and np.isfinite(p.ret[t, z])
                        and p.suitable[start : t + 1, z].all()
                    ):
                        others.append(other)
                cache[i, k] = (
                    i,
                    k,
                    day,
                    code,
                    name,
                    lock["confirmed"],
                    lock["wave"],
                    t - start,
                    others,
                    len(others),
                    lock["members"][code],
                )
            _, _, day, code, _, confirmed, wave, age, others, n, role = cache[i, k]
            require(
                confirmed < day
                and row.wave == wave
                and row.age == age
                and row.other in others
                and row.role == role
                and row.other_n == n
                and n > 0
                and row.link,
                "同伴不一致",
            )
            if fin:
                require(
                    row.announced < day
                    and row.period == receipts.window(day)
                    and row.bz_sales > 0
                    and row.company_sales > 0
                    and row.qualified
                    and (
                        row.direct
                        or (
                            row.comparables >= 5
                            and row.sales_rank <= row.sales_cut <= 3
                        )
                    ),
                    "财报未过",
                )
                if row.confirmed_peer_count:
                    require(row.confirmed_peer in others, "业务同伴未锁定")
            else:
                require(
                    row.qualified
                    and (
                        (row.direct and row.main_kw)
                        or (
                            row.leading
                            and row.cap_rank <= row.max_rank
                            and row.intro_kw
                        )
                    ),
                    "公司证据未过",
                )
        bounds.append(
            dict(
                book=book,
                mode=mode,
                signals=len(q),
                direct=int(q.direct.sum()),
                other_route=int((~q.direct).sum()),
                observed=int(q.observed.sum()),
                minimum_peer=q.other_n.min(),
                min_age=q.age.min(),
                max_age=q.age.max(),
            )
        )
    for v in cache.values():
        r = dict(zip(cols, v, strict=True))
        r["others"] = "、".join(r["others"])
        result.append(r)
    rows = pd.DataFrame(result)
    rows.to_parquet(OUT / f"verified_links_{book}.parquet", index=False)
    return bounds, len(rows)


def proof_sheet(p, mode, book="base", orders=None):
    q = pd.read_parquet(OUT / f"chosen_{book}_{mode}.parquet").reset_index()
    raw = pd.read_parquet(OUT / "universe.parquet")
    q = q.join(raw[["day", "code", "name"]], on="rid")
    all_links = pd.read_parquet(OUT / f"verified_links_{book}.parquet")
    q = q.merge(
        all_links[["rid", "k", "confirmed", "others"]],
        on=["rid", "k"],
        how="left",
        validate="one_to_one",
    )
    q["other_name"] = [stock_name(p.master, r.other, r.day) for r in q.itertuples()]
    categories = pd.read_csv(OUT / "concepts.csv").set_index("k")
    q["index_code"] = q.k.map(categories.code)
    q["theme"] = q.k.map(categories.name)
    financial = mode.startswith("joint_fin")
    if financial:
        q["path"] = np.where(q.direct, "财报主营", "分项收入龙头")
        q["evidence"] = q.bz_item
    else:
        notes = pd.read_csv(OUT / "business_excerpts.csv").fillna("")
        q = q.merge(
            notes[["code", "k", "main_text", "intro_text"]],
            on=["code", "k"],
            how="left",
            validate="many_to_one",
        )
        q["path"] = np.where(q.direct, "主营文本", "市值前列＋简介")
        q["evidence"] = np.where(q.direct, q.main_text, q.intro_text)
    if orders is None:
        orders = pd.read_csv(
            OUT / f"{mode}_orders.csv",
            dtype={k: str for k in ("signal", "entry", "exit_signal", "exit")},
        )
    left = orders[
        [
            "signal",
            "code",
            "entry",
            "exit_signal",
            "exit",
            "status",
            "net",
            "purchase",
            "sale",
            "theme",
            "wave",
        ]
    ].rename(columns={"signal": "day"})
    data = left.merge(
        q, on=["day", "code", "theme", "wave"], how="left", validate="many_to_one"
    )
    require(
        data.other.notna().all()
        and data.evidence.fillna("").ne("").all()
        and data.others.notna().all(),
        "有订单缺少业务证据",
    )
    names = dict(
        day="信号日",
        code="股票代码",
        name="信号日简称",
        index_code="概念指数",
        theme="概念",
        wave="锁定波段",
        confirmed="确认日",
        age="确认后交易日",
        other_n="有效同伴数",
        other="同伴样例",
        other_name="同伴简称",
        others="全部有效同群同概念同伴",
        path="业务依据",
        evidence="主营分项或原文",
    )
    if financial:
        names.update(
            bz_code="分项类型",
            period="报告期",
            actual_date="财报披露",
            announced="最晚公告",
            bz_sales="相关分项收入元",
            company_sales="合并收入元",
            ratio="收入占比",
            comparables="可比公司数",
            sales_rank="收入名次",
            sales_cut="龙头名次上限",
            confirmed_peer_count="同伴也有财报依据数",
            confirmed_peer="财报同伴样例",
        )
    else:
        names.update(
            main_kw="主营命中词",
            intro_kw="简介命中词",
            cap_rank="总市值名次",
            max_rank="市值名次上限",
        )
    names.update(
        entry="买入日",
        purchase="买价",
        exit_signal="卖出信号",
        exit="卖出日",
        sale="卖价",
        net="净收益率",
        status="订单状态",
    )
    return data[list(names)].rename(columns=names)


def main():
    check()
    financial_rows = audit_receipts()
    p, base = peers.load_panel()
    source, keep, _, _ = themes.source()
    members = [source.CM[name] for _, name in keep]
    wide = pd.read_parquet(OUT / "universe.parquet")
    raw = list(
        wide[["t", "j", "day", "code", "name"]].itertuples(index=False, name=None)
    )
    bounds = []
    distinct = {}
    for book in ("base", "quick", "long"):
        b, n = book_checks(p, base, book, raw, members)
        distinct[book] = n
        bounds.extend(b)
        print(book, n, flush=True)
    for mode in ("joint", "joint_fin", "joint_fin_peer"):
        csv(f"evidence_{mode}.csv", proof_sheet(p, mode))
    frame = pd.DataFrame(bounds)
    csv("link_audit.csv", frame)
    save(
        "proof_audit.json",
        dict(
            verified_income=financial_rows,
            unique_witnesses=distinct,
            chosen_rows=int(frame.signals.sum()),
            files=len(frame),
            empty_seen=frame[
                frame["mode"].isin(("joint_visible", "joint_fin_seen"))
            ].signals.tolist(),
        ),
    )
    print("disclosures", financial_rows, "links", frame.signals.sum(), flush=True)


if __name__ == "__main__":
    main()
