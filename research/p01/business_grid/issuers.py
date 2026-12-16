"""对照巨潮资讯披露的报告原件。仅用于复核已冻结候选，不参与任何策略信号。"""

import argparse
from hashlib import sha256
from io import BytesIO
import json
import logging
import re
import sys
from time import sleep
import unicodedata
from urllib.parse import urlparse

import pandas as pd

from . import disclosures, replay
from .settings import OUT, check, require

ROOT = OUT / "issuers"
TEMP = OUT / "tmp" / "pdfs"
COLS = ("code", "period", "bz_item")
TYPES = {"day": str, "period": str, "actual_date": str, "announced": str}


def data(scope):
    q = pd.read_parquet(OUT / "chosen_base_joint_fin.parquet")
    universe = pd.read_parquet(
        OUT / "universe.parquet", columns=["day", "code", "name"]
    )
    concepts = pd.read_csv(OUT / "concepts.csv").set_index("k")
    q = q.join(universe)
    q["concept"] = q.k.map(concepts.name)
    targets = {"fixed": OUT / "evidence_joint_fin.csv"}
    for stage in scope:
        if stage in ("grid", "cross"):
            path = OUT / "evaluation" / stage / "joint_fin"
            names = sorted(path.glob("*/joint_fin/evidence.csv"))
            require(names, "未找到对应阶段的财报复核单")
            targets.update({stage + "_" + f.parent.parent.name: f for f in names})
    q["leaders"] = ~q.direct
    keys = ["leaders"]
    for tag, path in targets.items():
        r = pd.read_csv(path, dtype={"信号日": str})
        lookup = set(zip(r["信号日"], r["股票代码"], strict=True))
        q[tag] = [(day, c) in lookup for day, c in zip(q.day, q.code, strict=True)]
        require(int(q[tag].sum()) == len(r), "订单没有找到财报 " + tag)
        if tag == "fixed":
            done = r[r.净收益率.notna()]
            closed = set(zip(done["信号日"], done["股票代码"], strict=True))
            q["closed"] = [
                (day, c) in closed for day, c in zip(q.day, q.code, strict=True)
            ]
        keys.append(tag)
    q = q.loc[q[keys].any(axis=1)].copy()
    q["selected"] = q.apply(lambda r: "|".join(k for k in keys if r[k]), axis=1)
    require(
        (q.announced < q.day).all() and q.link.all() and (q.other != q.code).all(),
        "证据前置失败",
    )
    return q.sort_values(["leaders", "fixed", "day"], ascending=[False, False, True])


# 同名原件逐份查过封面、金额和页码，以实际公告日、原件编号和哈希固定版本。
REVIEWED = {
    ("601699.SH", "20210630", "20210826"): (
        "1210859945",
        "5bbf1754dbf4418d",
        "同名 1210859944 为五页摘要，使用 212 页全文。",
    ),
    ("002092.SZ", "20250630", "20250816"): (
        "1224499668",
        "95fbd4416e0da59b",
        "同日另有 1224500046，两份第 16 页其他煤化工产品收入均为 1564671265.67 元。",
    ),
    ("002741.SZ", "20211231", "20220421"): (
        "1213001389",
        "545ad37620a35731",
        "原件后来标为已取消。2022-06-01 更正版本 1213571509 第 23 页及原件列示相同的 PCB 化学品和总收入，早于本次信号。",
    ),
}


def reports(api, code, period, day):
    """只接受对应实际披露日的正式年报或半年报，跳过摘要、外文及事后修订。"""
    r = api.anns_d(ts_code=code, ann_date=day, fields="ts_code,ann_date,title,url")
    suffix = period[:4] + ("年年度报告" if period.endswith("1231") else "年半年度报告")
    approved = REVIEWED.get((code, period, day))
    out = []
    for row in r.itertuples():
        if row.ann_date != day or row.ts_code != code:
            continue
        label = re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(row.title)))
        if not label.endswith((suffix, suffix + "全文", suffix + "(全文)")) and not (
            approved and label.endswith(suffix + "(已取消)")
        ):
            continue
        u = urlparse(str(row.url))
        if u.hostname != "static.cninfo.com.cn" or not re.fullmatch(
            r"/finalpage/[0-9-]+/\d+\.pdf", u.path, flags=re.I
        ):
            continue
        if approved and u.path.split("/")[-1].split(".")[0] != approved[0]:
            continue
        out.append(("https://static.cninfo.com.cn" + u.path, label))
    return sorted(set(out))


def fetch(api, item):
    import requests

    name = item.code + "_" + item.period
    dest = TEMP / (name + ".pdf")
    path = ROOT / "source" / (name + ".json")
    if path.is_file():
        info = json.loads(path.read_bytes())
        require(info["day"] == item.actual_date, "公告日期已变")
        if dest.is_file():
            raw = dest.read_bytes()
            require(sha256(raw).hexdigest() == info["sha256"], "文件指纹不符")
            return info, raw
        url = info["url"]
    else:
        options = reports(api, item.code, item.period, item.actual_date)
        require(len(options) == 1, f"报告检索到 {len(options)} 份")
        url, title = options[0]
        info = dict(
            code=item.code,
            period=item.period,
            day=item.actual_date,
            title=title,
            url=url,
        )
    r = requests.get(url, timeout=(10, 50), allow_redirects=False)
    require(r.status_code == 200 and r.content[:4] == b"%PDF", "原件响应不符合要求")
    digest = sha256(r.content).hexdigest()
    approved = REVIEWED.get((item.code, item.period, item.actual_date))
    if approved:
        require(digest.startswith(approved[1]), "手工认领的原件哈希变化")
        info["version_note"] = approved[2]
    if "sha256" in info:
        require(info["sha256"] == digest, "报告原件发生变动")
    info.update(sha256=digest, size=len(r.content))
    dest.write_bytes(r.content)
    path.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf8")
    return info, r.content


def compact(text):
    z = unicodedata.normalize("NFKC", text or "")
    z = re.sub(r"(?<=\d)\s+(?=\d)", "|", z)
    return re.sub(r"[\s,\u200b\u00ad]", "", z)


def matches(pages, key, value):
    # 只报逐字金额匹配。万元、千元必须按原精度可逆且页内可见单位。
    keywords = list(dict.fromkeys([compact(key), compact(key).split(":")[-1]]))
    evidence = []
    for scale, unit in [
        (1, "元"),
        (1000, "千元"),
        (10000, "万元"),
        (100000000, "亿元"),
    ]:
        scaled = value / scale
        if abs(round(scaled, 2) * scale - value) > 0.005:
            continue
        number = f"{scaled:.2f}"
        if number.endswith(".00"):
            number = number[:-3]
        pattern = re.compile(r"(?<!\d)" + re.escape(number) + r"(?!\d)")
        for ix, text in enumerate(pages):
            if number not in text or (scale != 1 and unit not in text):
                continue
            for m in pattern.finditer(text):
                before = text[max(0, m.start() - 200) : m.start()]
                distance = min(
                    [
                        len(before) - before.rfind(k) - len(k)
                        for k in keywords
                        if k and k in before
                    ]
                    + [999]
                )
                evidence.append((distance, ix + 1, unit))
    return min(evidence, default=(999, None, ""))


def parse(raw):
    if str(OUT / "reader") not in sys.path:
        sys.path.append(str(OUT / "reader"))
    from pypdf import PdfReader

    pdf = PdfReader(BytesIO(raw), strict=False)
    require(10 <= len(pdf.pages) <= 1000, "不是完整财报")
    return [compact(z.extract_text()) for z in pdf.pages]


def index_rows(rows, info, pages):
    result = []
    for row in rows.drop_duplicates(list(COLS)).itertuples():
        a, i, unit = matches(pages, row.bz_item, row.bz_sales)
        b, j, whole = matches(pages, "营业收入", row.company_sales)
        result.append(
            dict(
                **info,
                pages=len(pages),
                bz_item=row.bz_item,
                bz_sales=row.bz_sales,
                company_sales=row.company_sales,
                item_page=i,
                currency=unit,
                distance=a,
                revenue_page=j,
                revenue_currency=whole,
                revenue_distance=b,
                text_pages=sum(len(z) > 100 for z in pages),
                nearby=bool(a <= 45 and j is not None),
            )
        )
    return pd.DataFrame(result)


def peers(q):
    proof = pd.read_parquet(OUT / "financial_evidence.parquet")
    rows = []
    for r in q.itertuples():
        v = proof[
            (proof.period == r.period) & (proof.k == r.k) & (proof.announced < r.day)
        ]
        v = v.sort_values(["bz_sales", "code"], ascending=[False, True]).copy()
        v["position"] = range(1, len(v) + 1)
        v["signal"] = r.day
        v["selected_code"] = r.code
        v["chosen"] = v.code == r.code
        v["cap"] = min(3, (len(v) + 9) // 10) if len(v) >= 5 else 0
        require(
            int(v.chosen.sum()) == 1
            and v.loc[v.chosen, "position"].item() == r.sales_rank
            and len(v) == r.comparables
            and v.cap.iloc[0] == r.sales_cut,
            "回算可比公司不一致",
        )
        if not r.direct:
            require(r.sales_rank <= v.cap.iloc[0], "低占比未满足领先条件")
        rows.append(
            v[
                [
                    "signal",
                    "selected_code",
                    "concept",
                    "period",
                    "position",
                    "cap",
                    "chosen",
                    "code",
                    "bz_item",
                    "bz_sales",
                    "company_sales",
                    "ratio",
                    "announced",
                ]
            ]
        )
    out = pd.concat(rows, ignore_index=True)
    replay.persist(ROOT, "peers", out)


def checked(r, table):
    left = r[list(COLS) + ["bz_sales", "company_sales"]].drop_duplicates()
    z = left.merge(
        table, on=list(COLS), how="left", validate="one_to_one", suffixes=("", "_file")
    )
    require(
        z.bz_sales.eq(z.bz_sales_file).all()
        and z.company_sales.eq(z.company_sales_file).all(),
        "索引与金额不一致",
    )
    return table


def run(scope, limit, offline):
    for directory in (ROOT / "index", ROOT / "source", TEMP):
        directory.mkdir(exist_ok=True, parents=True)
    q = data(scope)
    groups = q.groupby(["code", "period"], sort=False)
    print("signals", len(q), "documents", len(groups), flush=True)
    if not limit:
        peers(q)
    api = None
    rows = []
    missing = []
    for k, ((code, period), v) in enumerate(groups):
        if limit and k >= limit:
            break
        item = v.iloc[0]
        dest = ROOT / "index" / f"{code}_{period}.csv"
        try:
            if dest.exists():
                t = pd.read_csv(dest, dtype={"period": str, "day": str})
                if set(v.bz_item) <= set(t.bz_item):
                    rows.append(checked(v, t))
                    continue
            require(not offline, "缺少本地凭据")
            if api is None:
                api = disclosures.client()
            meta, raw = fetch(api, item)
            pages = parse(raw)
            t = index_rows(v, meta, pages)
            t.to_csv(dest, encoding="utf-8-sig", index=False)
            rows.append(checked(v, t))
            print(
                k + 1,
                len(groups),
                code,
                period,
                len(pages),
                int(t.nearby.sum()),
                len(t),
                flush=True,
            )
            del raw, pages
        except Exception as e:
            # 报告核验与选股解耦。只记录不含凭证的原因，绝不根据投研结果去换金额。
            note = (
                str(e)
                if isinstance(e, ValueError) and len(str(e)) < 60
                else type(e).__name__
            )
            print("missing", k + 1, code, period, note, flush=True)
            missing.append(dict(code=code, period=period, issue=note))
        sleep(0.25)
    if limit:
        return
    replay.persist(
        ROOT, "pending", pd.DataFrame(missing, columns=["code", "period", "issue"])
    )
    require(rows, "没有找到披露报告")
    evidence = pd.concat(rows, ignore_index=True)
    keep = [
        "day",
        "code",
        "name",
        "period",
        "actual_date",
        "announced",
        "concept",
        "bz_item",
        "bz_sales",
        "company_sales",
        "ratio",
        "sales_rank",
        "comparables",
        "sales_cut",
        "wave",
        "other",
        "other_n",
        "leaders",
        "fixed",
        "closed",
        "selected",
    ]
    result = q[keep].merge(
        evidence.drop(columns=["day", "bz_sales", "company_sales"]),
        on=list(COLS),
        how="left",
        validate="many_to_one",
    )
    require(len(result) == len(q), "信号数不符")
    replay.persist(ROOT, "filings", result)
    print(len(result), result.url.notna().sum(), result.nearby.sum(), flush=True)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--include", choices=("grid", "cross"), nargs="*", default=[])
    cli.add_argument("--limit", type=int, default=0)
    cli.add_argument("--offline", action="store_true")
    opt = cli.parse_args()
    check()
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    run(opt.include, opt.limit, opt.offline)


if __name__ == "__main__":
    main()
