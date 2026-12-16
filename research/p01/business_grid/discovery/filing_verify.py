"""按信号当时的实际披露日核验交易用分项，保留可回查的原文、哈希和页码。"""

import argparse
import gzip
import json
import logging
import re
import sys
import unicodedata
from hashlib import sha256
from io import BytesIO
from time import perf_counter
from urllib.parse import urlparse

import numpy as np
import pandas as pd
import requests

from . import earnings, gross, mentions
from .common import init, dump, digest, table
from .. import disclosures, issuers
from ..settings import OUT, require

CACHE = OUT / "tmp/report_check"
sys.path.append(str(OUT / "reader_more"))


def article(code, period, actual, meta):
    if meta.ts_code != code or meta.ann_date != actual:
        return None
    label = re.sub(r"[\s_《》]+", "", unicodedata.normalize("NFKC", str(meta.title)))
    label = (
        label.replace("(已取消)", "").replace("(更新前)", "").replace("(全文)", "全文")
    )
    year = period[:4]
    if period.endswith("1231"):
        pattern = year + r"年?年度报告(全文|正文)?$"
    else:
        pattern = year + r"年?(半年度报告|半年报)(全文|正文|合并报告)?$"
    short = (
        code == "600123.SH"
        and period == "20250630"
        and label == "半年报全文(上网,包含财务报表及附注)"
    )
    short = short or (
        (code, period, label)
        in {
            ("601225.SH", "20211231", "年报全文"),
            ("601225.SH", "20231231", "年报全文"),
        }
        or (code, period, label) == ("601318.SH", "20230630", "中国平安2023年中期报告")
    )
    if not (re.search(pattern, label) or short):
        return None
    u = urlparse(str(meta.url))
    if u.hostname != "static.cninfo.com.cn" or not re.fullmatch(
        r"/finalpage/[0-9-]+/\d+\.pdf", u.path, flags=re.I
    ):
        return None
    return dict(
        code=code,
        period=period,
        day=actual,
        title=str(meta.title),
        url="https://static.cninfo.com.cn" + u.path,
    )


def raw_pdf(key, meta, local=None):
    path = CACHE / (key + ".pdf")
    source = local if local and local.exists() else path
    if source.is_file():
        raw = source.read_bytes()
    else:
        resp = requests.get(meta["url"], allow_redirects=False, timeout=(12, 65))
        if resp.status_code == 404:
            raise FileNotFoundError(meta["url"])
        require(
            resp.status_code == 200 and resp.content.startswith(b"%PDF"), "原件响应异常"
        )
        raw = resp.content
    value = sha256(raw).hexdigest()
    require(meta.get("sha256", value) == value, "原件变更")
    if not source.exists():
        source.write_bytes(raw)
    meta["sha256"] = value
    return raw


def read_pages(raw, key):
    import pypdfium2 as pdf

    path = CACHE / (key + ".pages.gz")
    if path.is_file():
        return json.loads(gzip.decompress(path.read_bytes()))
    with pdf.PdfDocument(raw) as doc:
        if len(doc) < 30 or len(doc) > 1000:
            return []
        pages = []
        for page in doc:
            text = page.get_textpage()
            try:
                pages.append(issuers.compact(text.get_text_bounded()))
            finally:
                text.close()
                page.close()
    path.write_bytes(
        gzip.compress(json.dumps(pages, ensure_ascii=False).encode(), compresslevel=1)
    )
    return pages


def read_other(raw, key):
    # 少数报告的字体映射无法由单一读取器处理。独立文本层只用于追溯。
    old = issuers.TEMP / (key + ".pages.gz")
    if old.exists():
        return json.loads(gzip.decompress(old.read_bytes()))
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LTTextContainer

    path = CACHE / (key + ".other.gz")
    if path.exists():
        return json.loads(gzip.decompress(path.read_bytes()))
    pages = []
    for p in extract_pages(BytesIO(raw)):
        text = "".join(e.get_text() for e in p if isinstance(e, LTTextContainer))
        pages.append(issuers.compact(text))
    path.write_bytes(
        gzip.compress(json.dumps(pages, ensure_ascii=False).encode(), compresslevel=1)
    )
    return pages


def full(pages, code, period):
    if len(pages) < 30:
        return False
    head = "".join(pages[:18]).replace("|", "")
    if (code, period) == ("601318.SH", "20230630"):
        return (
            len(pages) == 168
            and "中国平安保险" in head
            and "2023年中期报告" in head
            and "601318" in pages[164]
        )
    if (code, period) == ("600500.SH", "20231231"):
        # 封面图片已人工复核。前部编码不完整，额外核对内页审计报告的公司和会计年度。
        return (
            len(pages) == 365
            and "600500.SH" in head
            and "2023年年度报告" in pages[148]
            and "中化国际" in pages[148]
        )
    return (
        code[:6] in head
        and period[:4] in head
        and re.search(
            "半年度报告|半年报|中期報告"
            if period.endswith("0630")
            else "年度报告|年报|年報|年度報告",
            head,
        )
        and "报告摘要" not in pages[0][:90]
    )


def locate(api, code, period, date):
    name = code + "_" + period
    known = issuers.ROOT / "source" / (name + ".json")
    if known.is_file():
        meta = json.loads(known.read_bytes())
        require(
            meta["day"] == date and meta["code"] == code and meta["period"] == period,
            "披露日或证券冲突",
        )
        raw = raw_pdf(name, meta, issuers.TEMP / (name + ".pdf"))
        pages = read_pages(raw, meta["sha256"])
        if full(pages, code, period):
            return [(meta, raw, pages)]
    path = CACHE / (name + ".json")
    # 陕西煤业当日“2021年年度报告”是摘要，“年报全文”才是完整报告。
    # 旧缓存只按题名年份匹配时可能只取得第一份。
    supplement = (code, period, date) == ("601225.SH", "20211231", "20220428") and (
        not path.is_file()
        or not any(x.get("title") == "年报全文" for x in json.loads(path.read_bytes()))
    )
    if not path.is_file() or supplement:
        items = api.anns_d(
            ts_code=code, ann_date=date, fields="ts_code,ann_date,title,url"
        )
        choices = {}
        for row in items.itertuples():
            part = article(code, period, date, row)
            if part:
                choices[part["url"]] = part
        options = list(choices.values())
        if options:
            dump(path, options)
    else:
        options = json.loads(path.read_bytes())
    seen = {}
    missing = []
    for meta in options:
        require(
            meta["day"] == date and meta["code"] == code and meta["period"] == period,
            "公告时间错位",
        )
        try:
            raw = raw_pdf(name + "_" + meta["url"].split("/")[-1].split(".")[0], meta)
        except FileNotFoundError:
            missing.append(meta["url"])
            continue
        pages = read_pages(raw, meta["sha256"])
        if full(pages, code, period):
            seen[meta["sha256"]] = (meta, raw, pages)
    if options:
        dump(path, options)
    for good, _, _ in seen.values():
        good["unavailable"] = " ".join(missing)
    require(bool(seen), f"{len(options)} 份未识别为完整报告")
    return list(seen.values())


# 逐条核查表格跨行、显示精度、分部列序和单位。只认已审核页的指纹、分项和金额三者同时一致。
CONFIRMATIONS = {
    "1324c964921720f9": (
        12,
        "水泥",
        2781454303.06,
        "分行业水泥2781454303.06",
        "上半年按行业收入，续页有成本交叉核对",
    ),
    "8ee0ce8d9b38bf40": (
        16,
        "煤炭行业",
        4486927427.25,
        "分行业煤炭行业4486927427.25",
        "上半年按行业收入，第 229 页分部表可复核",
    ),
    "3d189f568a955177": (
        13,
        "印制电路板",
        2932091095.48,
        "分行业印制电路板2932091095.48",
        "营业收入分行业，末位换行",
    ),
    "5bae03c14a5f2c8a": (
        18,
        "数据中心行业",
        1397633804.53,
        "分行业数据中心行业1397633804.53",
        "营业收入分行业，末位换行",
    ),
    "f70bb99d9bbacb4e": (
        18,
        "印制电路板行业",
        1196143121.95,
        "印制电路板行业1196143121.95",
        "主营业务分行业，末三位换行",
    ),
    "41ec9bdf696e9e40": (
        17,
        "煤炭采掘业",
        144528272100.0,
        "煤炭采掘业14452827.21",
        "按行业列示，万元",
    ),
    "0dcb352b03550cbc": (
        163,
        "锂电池裁切板块",
        250941548.66,
        "营业收入250941548.66",
        "报告分部营业收入第一列",
    ),
    "3e32ebeaf8435cda": (
        145,
        "电冰箱",
        40302800944.89,
        "电冰箱40302800944.89",
        "产品类别的本期主营业务收入",
    ),
    "850dc825864bb4be": (
        201,
        "水泥板块",
        19513646074.13,
        "合计19513646074.13",
        "水泥板块分部收入合计，含分部间交易",
    ),
    "080827a40f33e613": (
        220,
        "煤炭采掘业",
        165015810621.26,
        "煤炭采掘业165015810621.26",
        "年报按行业分类收入",
    ),
    "6238ce02c60ae0bd": (
        199,
        "标准金",
        2205062339.46,
        "主营业务收入2205062339.46",
        "标准金分部主营业务收入第一列",
    ),
    "f4bcaa549f5f9fbc": (
        15,
        "国际海运",
        3050000000.0,
        "国际海运亿元30.5",
        "报告以亿元列示",
    ),
    "2bbdb42aa09600c2": (
        12,
        "水力发电",
        1694027099.13,
        "水力发电1694027099.13",
        "按产品列示，表格换行",
    ),
    "7ad9acd8cb30c01f": (
        130,
        "新能源发电业务分部",
        549052477.45,
        "549052477.45",
        "新能源发电业务分部主营收入，第三列",
    ),
    "0bcb0e6d3161d56e": (
        131,
        "新能源光伏分部",
        115113734.18,
        "115113734.18",
        "按分部披露的光伏营业收入",
    ),
    "093245afb6d40e83": (
        15,
        "锂电池及材料",
        1344963026.95,
        "1344963026.95",
        "表格换行",
    ),
    "e39d4be084224b3f": (14, "天然气销售", 7060050827.12, "7060050827.12", "表格换行"),
    "546c64b4aa3ca46e": (25, "黄金产品", 1615188604.80, "1615188604.80", "表格换行"),
    "eafad7e1ff788f7c": (
        12,
        "印制电路板",
        1618081132.51,
        "1618081132.51",
        "行业列示，表格换行",
    ),
    "bb0244ff6a447d72": (
        161,
        "风电分部",
        556585864.94,
        "556585864.94",
        "风电分部主营收入",
    ),
    "13912ea7b8c87840": (14, "光伏电池片", 3939999561.28, "3939999561.28", "表格换行"),
    "c13a0a54e7caf8d5": (21, "煤炭行业", 4164242380.61, "4164242380.61", "表格换行"),
    "a29309cca88213c3": (24, "PCB", 4268195322.10, "4268195322.10", "表格换行"),
    "fdf7b229ec65607b": (
        20,
        "光伏行业",
        1423242455.90,
        "1423242455.9",
        "原表显示一位小数",
    ),
    "236bb9ca45f59a6e": (
        156,
        "光伏业务",
        58155527084.38,
        "58155527084.38",
        "主营业务收入第二列",
    ),
    "351fda091560354d": (
        24,
        "煤炭",
        134328000000.00,
        "营业收入百万元134328",
        "分部抵销前，百万元",
    ),
    "4889e824db071fd2": (16, "印制电路板", 2265210083.30, "2265210083.30", "表格换行"),
    "1785dd2967a56a1c": (
        175,
        "风电分部",
        484156897.20,
        "484156897.20",
        "主营业务收入第三列",
    ),
}
BEVERAGES = "https://static.cninfo.com.cn/finalpage/2021-08-27/1210870734.PDF"
BEVERAGE_HASH = "69c87cc019ae7c1438363ee1d2197d39d90455a47a3ad23742833d6a49610a0b"
STEEL_HASH = "ff7f1104adcdd01a"
STEEL_SALES = 12564188876.25


def audit_amount(row, meta, pages, result):
    tag = meta["sha256"][:16]
    values = dict(
        verified_amount=np.nan, amount_url="", amount_source="", amended=False
    )
    if (
        tag == "24a0b928026c137f"
        and row.item == "新能源客车"
        and str(row.signal) > "20220506"
    ):
        # 首发被取消。更正后重新披露的完整报告亦早于该笔信号，收入分项金额一致。
        replacement = dict(
            url="https://static.cninfo.com.cn/finalpage/2022-05-06/1213281586.PDF",
            sha256="88697763c59894d6470f112311c749afb8312590785ed7d2149b5e682f2efebd",
        )
        raw = raw_pdf("000957_2021_corrected", replacement)
        source = read_pages(raw, replacement["sha256"])
        require(
            "新能源客车" in source[13]
            and "3218464250.79" in source[13].replace("|", "")
            and abs(row.amount - 3218464250.79) < 0.005
            and result["amount_page"] == 14,
            "更正报告金额不符",
        )
        values.update(
            verified_amount=row.amount,
            amount_url=replacement["url"],
            amount_source="20220506 更正报告与原报告金额一致",
        )
    if tag == "26eaf339b5dd90ea" and row.item == "染料及中间体":
        # 福莱蒽特分部表跨三页。第一页列头，下一页境内与境外，第三页第一栏收入。
        heading, regions, total = (pages[i].replace("|", "") for i in (122, 123, 124))
        amount = 448488161.16
        require(
            "染料及中间体胶膜合计营业收入营业成本" in heading
            and "境内367209750.15" in regions
            and "境外81278411.01" in regions
            and "在某一时点确认收入448488161.16" in total
            and abs(367209750.15 + 81278411.01 - amount) < 0.005
            and abs(row.amount - amount) < 0.005,
            "染料及中间体跨页分项不符",
        )
        values.update(
            verified_amount=amount, amount_source="123 至 125 页，第一分部及境内外加总"
        )
        result["amount_page"] = 125
    if tag in CONFIRMATIONS:
        page, key, value, visible, explain = CONFIRMATIONS[tag]
        if key != row.item:
            return values
        text = pages[page - 1].replace("|", "")
        require(
            visible in text and key in text and abs(row.amount - value) < 0.005,
            "原文精度复核失败",
        )
        values.update(verified_amount=value, amount_source=explain)
        result["amount_page"] = page
    if tag == "6d1bffd8bf4c60a0" and row.item == "高档白酒":
        import pypdfium2 as pdf

        data = raw_pdf("603589_daily", dict(url=BEVERAGES, sha256=BEVERAGE_HASH))
        with pdf.PdfDocument(data) as doc:
            plain = issuers.compact(doc[0].get_textpage().get_text_bounded())
        require(
            "603589" in plain
            and "高档白酒212427.12" in plain
            and "万元" in plain
            and abs(row.amount - 2124271200) < 0.005
            and meta["day"] == "20210827",
            "经营数据金额不符",
        )
        values.update(
            verified_amount=row.amount,
            amount_url=BEVERAGES,
            amount_source="同日经营数据公告，万元",
        )
        result["amount_page"] = 1
    if tag == STEEL_HASH and row.item == "特钢业分部":
        page = pages[170].replace("|", "")
        require(
            "项目特钢业分部采掘业分部" in page
            and "营业收入12564188876.25" in page
            and "12752268662.43" in page,
            "方大特钢表格位置或金额变化",
        )
        values.update(
            verified_amount=STEEL_SALES,
            amended=abs(STEEL_SALES - row.amount) > 0.005,
            amount_source="以半年报第171页特钢业分部营业收入复核",
        )
        result["amount_page"] = 171
    if result["amount_page"] and pd.isna(values["verified_amount"]):
        values.update(verified_amount=row.amount, amount_source="原文分项及金额")
    return values


# 初次披露日与利润表采用版本的日期可能不同。逐项复核修订件，未登记版本仍拒绝。
REVISED = {
    ("600243.SH", "20220630", "20220831", "20221124"): (
        "https://static.cninfo.com.cn/finalpage/2022-11-24/1215186538.PDF",
        "c1856e15d16e6ede5f22a7a0c97dcfd540185573725b64861d8015fae1b4b920",
    ),
}


def effective_reports(x):
    """核对财务分项实际采用的报告版本，禁止把修订数据回填到初次披露日。

    日期不一致时保留 initial_date。这里只核验登记与先后顺序，
    具体文件的哈希、页码和金额另由 versions 及后续原文检查核对。
    """
    out = x.copy()
    if not (x.verified & pd.to_numeric(x.actual_date).ne(x.announced)).any():
        return out
    out["initial_date"] = x.actual_date
    for row in x[
        x.verified & pd.to_numeric(x.actual_date).ne(x.announced)
    ].itertuples():
        date = str(int(row.announced)) if pd.notna(row.announced) else ""
        key = row.code, row.period, row.actual_date, date
        require(
            key in REVISED and row.actual_date < date < row.signal,
            "缺少经核实并早于信号的修订件",
        )
        out.at[row.Index, "actual_date"] = date
    return out


def versions(api, sample):
    if getattr(sample, "initial_date", sample.actual_date) == sample.actual_date:
        return locate(api, sample.code, sample.period, sample.actual_date)
    key = (sample.code, sample.period, sample.initial_date, sample.actual_date)
    url, sha = REVISED[key]
    meta = dict(
        url=url,
        sha256=sha,
        code=sample.code,
        period=sample.period,
        day=sample.actual_date,
        title="青海华鼎2022年半年度报告（修订版）",
    )
    raw = raw_pdf("600243_amended", meta)
    pages = read_pages(raw, sha)
    require(
        full(pages, sample.code, sample.period)
        and "修订版" in pages[0]
        and "营业收入272039076.01" in pages[4].replace("|", "")
        and "文化传播47659696.59" in pages[97].replace("|", ""),
        "修订版本或分项不同",
    )
    return [(meta, raw, pages)]


def check(api, group, terms, alternate):
    sample = group.iloc[0]
    docs = versions(api, sample)
    out = []
    for row in group.drop_duplicates(["k", "item", "amount"]).itertuples():
        item = row.item if pd.notna(row.item) else ""
        found = []
        for meta, raw, pages in docs:
            terms_hit = mentions.extract(pages, row, terms[row.k])
            method = "pdfium"
            if item and not terms_hit["amount_page"] and alternate:
                try:
                    other = read_other(raw, meta["sha256"])
                    amount = mentions.extract(other, row, [])["amount_page"]
                    if amount > 0:
                        terms_hit["amount_page"] = amount
                        method = "independent"
                except Exception as exc:
                    method += "+" + type(exc).__name__
            cancelled = "已取消" in meta["title"]
            corroboration = audit_amount(row, meta, pages, terms_hit)
            found.append(
                dict(
                    code=row.code,
                    period=row.period,
                    k=row.k,
                    item=item,
                    hash=meta["sha256"],
                    url=meta["url"],
                    title=meta["title"],
                    pages=len(pages),
                    reading=method,
                    cancelled=cancelled,
                    versions=len(docs),
                    unavailable=meta.get("unavailable", ""),
                    **terms_hit,
                    **corroboration,
                )
            )
        # 两个同名全文仅在所用分项在所有版本得到印证时记为金额一致。
        info = found[0]
        info["amount_confirmed"] = bool(item) and all(
            z["amount_page"]
            and (not z["cancelled"] or z["amount_source"].startswith("20220506"))
            and not z["unavailable"]
            for z in found
        )
        info["other_urls"] = " ".join(z["url"] for z in found[1:])
        out.append(info)
    return out


def source(ledger):
    frame = pd.read_csv(
        ledger, dtype={"period": str, "signal": str}, float_precision="round_trip"
    )
    info = pd.concat(
        [
            pd.read_parquet(earnings.source("disclosure", p))
            for p in frame.period.unique()
        ]
    )
    x = frame.merge(
        info,
        left_on=["code", "period"],
        right_on=["ts_code", "end_date"],
        how="left",
        validate="many_to_one",
    )
    require((x.signal > x.actual_date.fillna("99999999")).all(), "未披露分项")
    x = effective_reports(x)
    require(
        (~x.verified | pd.to_numeric(x.actual_date).eq(x.announced)).all(),
        "分项日与披露日不一致",
    )
    names = pd.read_csv(OUT / "financial_terms.csv", keep_default_na=False)
    x["concept"] = x.k.map(names.set_index("k").concept)
    x["bz_item"] = x["item"].fillna("")
    x["bz_sales"] = x["amount"]
    x["item"] = x["bz_item"]
    return x.sort_values(["verified", "signal"], ascending=[False, True])


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--label", default="pilots")
    cli.add_argument("--skip-alternate", action="store_true")
    cli.add_argument("--limit", type=int, default=0)
    options = cli.parse_args()
    logging.getLogger("pdfminer").setLevel(logging.ERROR)
    init()
    CACHE.mkdir(exist_ok=True, parents=True)
    target = gross.DIR / options.label
    frame = source(target / "ledger.csv")
    terms = mentions.words()
    api = disclosures.client()
    groups = frame.groupby(["code", "period", "actual_date"], sort=False)
    start = perf_counter()
    ids = []
    errors = []
    for i, ((code, period, date), group) in enumerate(groups, 1):
        try:
            ids.extend(
                dict(**row, actual_date=date)
                for row in check(api, group, terms, not options.skip_alternate)
            )
        except Exception as exc:
            note = str(exc)[:50] if isinstance(exc, ValueError) else type(exc).__name__
            errors.append(dict(code=code, period=period, issue=note))
            print("issue", code, period, note, flush=True)
        if i % 30 == 0:
            print(
                "report",
                i,
                len(groups),
                len(errors),
                round(perf_counter() - start, 2),
                flush=True,
            )
            require(len(errors) < max(20, i * 0.15), "原件读取错误过多")
        if options.limit == i:
            break
    require(len(ids) > 0, "未获得有效原件")
    x = frame.merge(
        pd.DataFrame(ids),
        on=["code", "period", "actual_date", "k", "item"],
        how="left",
        validate="many_to_one",
    )
    x["evidence"] = np.select(
        [x.hash.isna(), x.amount_confirmed.eq(True), x.level.ge(2), x.level.ge(1)],
        ["原件未确认", "分项与金额同页", "经营语境线索", "词项线索"],
        default="未定位词项",
    )
    x.loc[x.amended.eq(True), "evidence"] = "分项金额已校正"
    x["link"] = x.amount_url.replace("", None).fillna(x.url).fillna(
        ""
    ) + x.amount_page.where(x.amount_page.gt(0), x.page).map(
        lambda p: "#page=" + str(int(p)) if pd.notna(p) and p > 0 else ""
    )
    prefix = "sample_" if options.limit else ""
    table(
        target / (prefix + "citations.csv"),
        x.drop(columns=["ts_code", "end_date", "bz_item", "bz_sales"]),
    )
    table(
        target / (prefix + "missing.csv"),
        pd.DataFrame(errors, columns=["code", "period", "issue"]),
    )
    stats = x.groupby(["verified", "evidence"]).size().unstack(fill_value=0)
    print(stats.to_string(), flush=True)
    dump(
        target / (prefix + "sources.json"),
        dict(
            ledger=digest(target / "ledger.csv"),
            groups=len(groups),
            errors=errors,
            actual=int(x.hash.notna().sum()),
            same_page=int(x.amount_confirmed.eq(True).sum()),
            sha=digest(target / (prefix + "citations.csv")),
        ),
    )


if __name__ == "__main__":
    main()
