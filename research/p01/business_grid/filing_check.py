"""保留分项和营收在公告中的位置，区分自动文本查验、人工看图查验和未能确认。"""

from decimal import Decimal
import pandas as pd

from . import issuers, replay
from .settings import check, require

# 以报告内容指纹及科目锁定人工看图记录。页码按 PDF 顺序（从 1 起），不取印刷页码。
VISUAL = {
    ("a0c3c0c192389bd9", "移动端游戏"): (
        13,
        "3492280218.46",
        "元",
        "分产品营业收入列，末位换行。",
    ),
    ("81efd30698e0e85d", "港口航运物流"): (
        14,
        "1176080642.46",
        "元",
        "营业收入构成分行业表，末位换行。",
    ),
    ("9f94fb34a4d1d39b", "创新药研发生产服务"): (
        19,
        "1883689679.19",
        "元",
        "营业收入构成分产品表，末位换行。",
    ),
    ("f70bb99d9bbacb4e", "印制电路板行业"): (
        18,
        "1196143121.95",
        "元",
        "主营业务分行业情况，营业收入列。",
    ),
    ("2cde370d9b596115", "物业管理"): (
        12,
        "2259490380.75",
        "元",
        "主营业务分行业情况，营业收入列",
    ),
    ("c9d79c00849ce5f5", "黄金"): (
        225,
        "25411612986",
        "元",
        "产品和劳务信息，2023 年 1 至 6 月营业收入列",
    ),
    ("28e5a2a730a9ce90", "传感器"): (
        16,
        "31005.44",
        "万元",
        "产品类别表，2024 年上半年列。单位见第 15 页末",
    ),
    ("bd082bbf06f61a0b", "旅游服务分部"): (
        133,
        "37636.51",
        "万元",
        "报告分部财务信息，主营业务收入行",
    ),
}
UNITS = {"元": 1, "千元": 1000, "万元": 10000, "亿元": 100000000}


def review(row):
    key = (str(row.sha256)[:16], row.bz_item)
    if key == ("482357af8901a31f", "索道缆车业务"):
        return (
            "单位冲突",
            136,
            "待核",
            "分部表写元，列示 16,266.32，合计 37,659.80。第 115 页主营合计 376,598,020.63 元。按万元推断可对上，保留未核实。",
        )
    if key in VISUAL:
        page, number, unit, note = VISUAL[key]
        require(
            1 <= page <= row.pages
            and abs(Decimal(number) * UNITS[unit] - Decimal(str(row.bz_sales)))
            <= Decimal(".005"),
            "看图金额与数据行不一致",
        )
        return "逐页读表", page, unit, note
    if pd.notna(row.nearby) and row.nearby and pd.notna(row.item_page):
        return "科目和金额近邻匹配", int(row.item_page), row.currency, ""
    return "未核实", row.item_page, row.currency, "未在同页找到足够接近的科目和金额"


def seal(data):
    records = []
    for row in data.itertuples():
        how, page, unit, note = review(row)
        confirmed = how in ("逐页读表", "科目和金额近邻匹配") and pd.notna(
            row.revenue_page
        )
        records.append(
            dict(method=how, proof_page=page, unit=unit, note=note, matched=confirmed)
        )
    proof = data.reset_index(drop=True).join(pd.DataFrame(records))
    require(
        (proof.announced < proof.day).all()
        and (proof.actual_date <= proof.announced).all(),
        "发生未披露引用",
    )
    require(
        (proof.bz_sales / proof.company_sales - proof.ratio).abs().max() < 1.0e-10,
        "原始分项比例不符",
    )
    proof["link"] = proof.apply(
        lambda r: f"{r.url}#page={int(r.proof_page)}"
        if pd.notna(r.url) and pd.notna(r.proof_page)
        else "",
        axis=1,
    )
    return proof


def main():
    check()
    proof = seal(pd.read_csv(issuers.ROOT / "filings.csv", dtype=issuers.TYPES))
    replay.persist(issuers.ROOT, "verified", proof)
    records = []
    for name, group in (
        ("所有入表信号", proof),
        ("固定拟单", proof[proof.fixed]),
        ("固定平仓", proof[proof.closed]),
        ("排名分支候选", proof[proof.leaders]),
    ):
        records.append(
            dict(
                sample=name,
                signals=len(group),
                documents=len(group[["code", "period"]].drop_duplicates()),
                found=group.url.notna().sum(),
                checked=group.matched.sum(),
                visual=(group.method == "逐页读表").sum(),
                unresolved=(~group.matched).sum(),
            )
        )
    out = pd.DataFrame(records)
    replay.persist(issuers.ROOT, "coverage", out)
    print(out.to_string(index=False))


if __name__ == "__main__":
    main()
