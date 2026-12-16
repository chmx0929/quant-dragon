"""从解禁原件提取正式流通日期，记录披露和首次可知日。"""

import argparse
import gzip
import json
import re
from time import perf_counter
import pandas as pd
from . import (
    release_source as src,
    issue_terms as terms,
    issue_radar as ir,
    nested,
    optical,
    event_docs as docs,
    pool,
    vesting,
)
from .common import digest, init, dump, table
from ..settings import END, require

DIR = src.DIR / "dates"
DELAY = re.compile(
    r"(?:延迟|延期|推迟|调整|提前|变更|顺延|改为|变更为|上市日改为).{0,8}$"
)
LIST = re.compile(
    r"(?:上市流通|可上市|流通上市|上市交易|解除限售.{0,7}上市|解禁.{0,7}上市|可流通|解锁.{0,7}上市|解除限售|解禁|上市|流通)(?:的)?(?:首日|日期|日|时间|时点|起始日)(?:为|即|是|在|[:为]|定于|拟为|调整为|变更为|预计为|将于|:为|于|为:|具体为|\*|当日|拟定为){0,5}$"
)
AFTER = re.compile(
    r"^(?:\((?:星期|周)[一二三四五六天日]\))?[,:;、]*(?:起|开始|可以|正式|可|在|通过|于|将|已|全部|其|的|上海|深圳|股转|证券|系统|上交所|深交所|交易所|本公司|上市公司|主板|实施|即可|办理|进行|为){0,10}(?:解除限售并上市|上市流通|上市交易|解禁上市|挂牌交易|解锁上市|可流通)"
)
BEFORE = re.compile(
    r"(?:上市流通|开始流通|本次流通|解禁上市|限售股份|新增流通股|本次解除限售|流通上市|恢复上市|股票上市|解锁股票|股份上市).{0,7}(?:将于|将自|定于|日期|具体为|自|日为|时间|于|为|起始日|是|:|日|时间为){1,3}$"
)
WEAK = re.compile(
    r"(?:解锁日|解锁日期|限售期满日期|可解除限售时间|解除限售日|起始日|锁定期至|限售期至|届满日)(?:为|是|于|:){0,3}$"
)
NEVER = re.compile(
    r"发行价|核准|董事会|证监会|本次股东大会|除权|除息|证券登记结算|股权登记日|限售股份登记日|首次上市日期|发行之日|审议|公告披露|承诺日"
)
PRIMARY = re.compile(
    r"限售.{0,15}(?:股票|股份|上市|流通)|上市流通|流通上市|解禁上市|解禁股|限售期届满|解除限售的提示|解锁.{0,10}上市|股份上市.{0,8}提示"
)
UNRELATED = re.compile(
    r"员工持股计划|转债|债券|投资基金|子公司|参股|外资股|境外上市|存托凭证|关于筹划|金融债|国有股转持|非上市企业"
)
REVISIONS = re.compile(r"已取消|已更正|已修订|已更新|已废止|撤销")


def category(title):
    if re.search(r"激励|限制性股票|期权|解锁|激励对象", title):
        return "股权激励"
    if re.search(r"股改|股权分置", title):
        return "股改"
    if re.search(r"首次公开发行|首发|首次发行|发行前持有|网下配售", title):
        return "首发"
    if re.search(
        r"购买资产|重组|吸收合并|发行股份及|非公开发行|增发|特定对象发行|配套资金|收购资产|重整|发行股票|发行股份",
        title,
    ):
        return "再融资"
    return "不确定"


def identify(left, right):
    section = re.split("[。；;!?]", left)[-1]
    if re.search(
        r"限售(?:期|期限).{0,8}(?:开始|起算)|发行价格|刊登|披露.{0,10}公告",
        section[-18:],
    ) and not AFTER.match(right):
        return ""
    if DELAY.search(section) and re.search(r"上市|解禁|流通|交易", left[-60:]):
        return "调整日期"
    if NEVER.search(section[-14:]):
        return "上市表述" if AFTER.match(right) else ""
    if LIST.search(section):
        return "日期明示"
    if AFTER.match(right):
        return "后接上市"
    if BEFORE.search(section):
        return "前接上市"
    if WEAK.search(section):
        return "期限待核"
    return ""


def timeline(pages, day):
    lower = pool.plus(day, -12)
    upper = pool.plus(day, 366)
    results = {}
    for page, text in enumerate(pages, 1):
        for hit in terms.STAMP.finditer(text):
            date = terms.valid_date(hit)
            if not date or not lower <= date <= upper:
                continue
            left = text[max(0, hit.start() - 72) : hit.start()]
            right = text[hit.end() : hit.end() + 55]
            expression = identify(left, right)
            if not expression:
                continue
            key = (date, expression)
            results.setdefault(
                key, dict(due=date, evidence=expression, page=page, past=date < day)
            )
    return sorted(results.values(), key=lambda x: (x["due"], x["page"]))


def cached(file):
    rows = []
    for v in file.itertuples():
        path = docs.DIR / "texts" / (v.key + ".gz")
        if not path.is_file():
            continue
        cache = json.loads(gzip.decompress(path.read_bytes()))
        name = docs.DIR / "originals" / v.url.rsplit("/", 1)[-1].upper()
        require(digest(name) == cache["sha"], "临时原件有变")
        rows.append(dict(key=v.key, sha=cache["sha"], error=""))
    return file.merge(pd.DataFrame(rows), on="key", validate="many_to_one")


def extract(file):
    print(len(file), flush=True)
    rows = []
    review = []
    for x in file.itertuples():
        record = vesting.common(x)
        record["close_seen"] = ir.embargo(x.ann_date, record["close_seen"])
        pages, method = optical.text(x)
        relevant = not bool(UNRELATED.search(x.title)) and bool(PRIMARY.search(x.title))
        changes = bool(REVISIONS.search(x.title))
        info = dict(
            **record,
            key=x.key,
            sha=x.sha,
            method=method,
            kind=category(x.title),
            future_tag=changes,
            relevant=relevant,
        )
        # 标题后加的取消标记只在验后报告中展示，严禁用于排序及排除。
        matches = timeline(pages, x.ann_date)
        exact = set()
        for r in matches:
            strong = bool(
                r["evidence"] not in ("期限待核", "上市表述")
                and relevant
                and method != "无正文"
            )
            if strong and not r["past"]:
                exact.add(r["due"])
            rows.append(dict(**info, **r, strong=strong))
        review.append(
            dict(
                **info, printed=len(matches), future=len(exact), multiple=len(exact) > 1
            )
        )
    return pd.DataFrame(rows), pd.DataFrame(review)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument(
        "--source", choices=("cached", "checking", "verified"), default="verified"
    )
    a = cli.parse_args()
    init()
    timer = perf_counter()
    if a.source == "cached":
        file = cached(
            pd.read_csv(
                nested.read(src.DIR / "source", "titles.csv"),
                dtype=str,
                keep_default_na=False,
            )
        )
    else:
        file = pd.read_csv(
            nested.read(src.DIR / a.source, "documents.csv"),
            dtype=str,
            keep_default_na=False,
        )
    events, summary = extract(file)
    require(
        len(summary) == len(file)
        and (events.disclosed <= END).all()
        and (events.open_seen >= events.disclosed).all()
        and (events.close_seen > events.disclosed).all(),
        "流通日披露时点或数量不符",
    )
    root = DIR / a.source
    table(root / "calendar.csv", events)
    table(root / "documents.csv", summary)
    table(
        root / "inspect.csv",
        summary[(summary.future == 0) | summary.multiple | summary.future_tag],
    )
    dump(
        root / "audit.json",
        dict(
            items=len(summary),
            events=len(events),
            before=int(events.past.sum()),
            sources=int((summary.future > 0).sum()),
            multiple=int(summary.multiple.sum()),
            operator=digest(__file__),
            files={
                k: digest(root / k)
                for k in ("calendar.csv", "documents.csv", "inspect.csv")
            },
        ),
    )
    print(events.evidence.value_counts().to_dict(), flush=True)
    print(
        pd.crosstab(summary.relevant, summary.future.clip(upper=2)).to_string(),
        flush=True,
    )
    print(len(events), len(summary), round(perf_counter() - timer, 2), flush=True)


if __name__ == "__main__":
    main()
