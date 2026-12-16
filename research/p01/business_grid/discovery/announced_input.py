"""从原始公告提取风险。实际解禁记录不参与预计期的缩短。"""

import argparse
from dataclasses import dataclass
from functools import lru_cache
import sys
import numpy as np
import pandas as pd
from . import (
    early_docs as former,
    event_checks as ec,
    issue_radar as rd,
    pool,
    release_dates as dates,
    risk_candidates as rc,
)
from .common import init, digest, dump, table
from ..settings import OUT, END, require

ROOT = rd.DIR / "extended"
DIR = rc.DIR / "evidence"


@dataclass(frozen=True)
class Rule:
    label: str
    origins: tuple
    post: int
    radius: int = -1
    provider: bool = True
    notices: bool = True
    broader: bool = False


# 供应商同口径、逐层归因、只用公告证据。负半径表示不提前结束预计的附加期。
RULES = (
    Rule("原严格池", (), 0, notices=False),
    Rule("监管增补及正式流通", (), 0),
    Rule("增加明示日期", rd.ANNOUNCED, 0),
    Rule("增加登记上市期限", rd.EXPLICIT, 0),
    Rule("准确日后延15天", rd.EXPLICIT, 15, 0),
    Rule("准确日后延60天", rd.EXPLICIT, 60, 0),
    Rule("准确日后延60天不缩短", rd.EXPLICIT, 60),
    Rule("同类近7天后延60天", rd.EXPLICIT, 60, 7),
    Rule("同类近15天后延60天", rd.EXPLICIT, 60, 15),
    Rule("含推算后延60天", rd.ALL, 60, 0),
    Rule("含推算后延365天", rd.ALL, 365, 0),
    Rule("含推算不缩短365天", rd.ALL, 365),
    Rule("含日期弱证据", rd.ALL, 60, 0, broader=True),
    Rule("公告独立正式流通", (), 0, provider=False),
    Rule("公告独立登记上市期限", rd.EXPLICIT, 0, provider=False),
    Rule("公告独立后延15天", rd.EXPLICIT, 15, 0, provider=False),
    Rule("公告独立后延60天", rd.EXPLICIT, 60, 0, provider=False),
    Rule("公告独立近7天后延60天", rd.EXPLICIT, 60, 7, provider=False),
    Rule("公告独立含推算", rd.ALL, 60, 0, provider=False),
    Rule("公告独立含推算后延365天", rd.ALL, 365, 0, provider=False),
    Rule("公告独立含日期弱证据", rd.ALL, 60, 0, provider=False, broader=True),
)


def initial():
    sys.path.append(str(OUT / "reader_more"))
    rd.prepare([(r, False) for r in [rd.ids.DIR, rd.ix.DIR, former.DIR]], ROOT)


@lru_cache(maxsize=131072)
def plus(day, delta):
    return pool.plus(day, int(delta))


def formal_records(raw, broad=False):
    """后续修改标记始终忽略。正式日期必须不早于对应披露日。"""
    ok = raw.strong.eq("True")
    if broad:
        ok |= raw.relevant.eq("True") & raw.method.isin(("文字", "识别"))
    q = raw[ok & raw.past.eq("False")].copy()
    require(
        (
            (q.due >= q.disclosed)
            & (q.disclosed <= END)
            & (q.open_seen >= q.disclosed)
            & (q.close_seen > q.disclosed)
        ).all(),
        "正式披露时钟",
    )
    cols = ["code", "kind", "key", "disclosed", "due", "close_seen", "open_seen"]
    return q[cols].drop_duplicates()


def interpret(terms):
    t = terms.copy()
    t["kind"] = t.kind.replace({"重组": "再融资"})
    # 延长、混合发行、无类别公告不解除预计项。多次披露不合并成更早的可用时间。
    t.loc[~t.kind.isin(("首发", "再融资")), "kind"] = "不确定"
    require(
        (t.disclosed <= END).all()
        and (t.close_seen > t.disclosed).all()
        and (t.open_seen >= t.disclosed).all(),
        "发行时钟",
    )
    return t


def periods(terms, formal, rule):
    """日期均为闭区间。原预计末日之后才能缩短，最多缩短到正式流通日当晚。
    对任何一个当时未知的确认，事件区间均至少保留到该确认可使用的前一日。
    """
    cols = [
        "code",
        "kind",
        "due",
        "disclosed",
        "close_seen",
        "open_seen",
        "key",
        "origin",
    ]
    q = (
        terms[terms.origin.isin(rule.origins)][cols]
        .drop_duplicates()
        .reset_index(drop=True)
    )
    require(rule.post >= 0, "延迟必须非负")
    for field in ("close", "open"):
        q[field + "_last"] = q.due.map(lambda d: plus(d, rule.post))
        q[field + "_proof"] = ""
    if q.empty or rule.radius < 0 or not rule.post or formal.empty:
        return q
    proof = formal[formal.kind.isin(["首发", "再融资"])]
    merged = q.reset_index().merge(proof, on=["code", "kind"], suffixes=("", "_f"))
    good = merged[
        (merged.disclosed <= merged.disclosed_f)
        & (merged.key != merged.key_f)
        & (merged.due_f >= merged.due.map(lambda d: plus(d, -rule.radius)))
        & (merged.due_f <= merged.due.map(lambda d: plus(d, rule.radius)))
    ].copy()
    if good.empty:
        return q
    for field in ("close", "open"):
        k = field + "_last"
        good["last"] = [
            max(a, b, plus(d, -1))
            for a, b, d in zip(
                good.due, good.due_f, good[field + "_seen_f"], strict=True
            )
        ]
        top = (
            good[good["last"] < good[k]]
            .sort_values(["last", field + "_seen_f", "key_f"])
            .drop_duplicates("index")
        )
        q.loc[top["index"], k] = top["last"].to_numpy()
        q.loc[top["index"], field + "_proof"] = top.key_f.to_numpy()
        require((q[k] >= q.due).all(), "提前解除预计期限")
    return q


def official(q):
    return q.assign(close_last=q.due, open_last=q.due)


def flags(p, q):
    stamps = np.asarray(p.days)
    cols = ["code", "due", "close_seen", "open_seen", "close_last", "open_last"]
    r = q[q.code.isin(p.col)][cols].drop_duplicates()
    first = np.searchsorted(
        stamps, np.asarray([plus(d, -30) for d in r.due], dtype=str)
    )
    ids = r.code.map(p.col).to_numpy(dtype=int)
    result = []
    for field in ("close", "open"):
        valid = np.zeros((len(stamps) + 1, len(p.codes)), dtype=np.int32)
        begin = np.maximum(
            np.searchsorted(stamps, r[field + "_seen"].to_numpy(dtype=str)),
            first - (field == "close"),
        )
        end = np.searchsorted(
            stamps, r[field + "_last"].to_numpy(dtype=str), side="right"
        )
        ok = begin < end
        np.add.at(valid, (begin[ok], ids[ok]), 1)
        np.add.at(valid, (end[ok], ids[ok]), -1)
        np.cumsum(valid, out=valid, axis=0)
        require(valid.min() >= 0 and not valid[-1].any(), "风险窗口非闭合")
        result.append(valid[:-1] > 0)
    return tuple(result)


def prepare():
    src = former.DIR / "checked"
    terms = interpret(rd.read(ROOT, "calendar"))
    a = rd.read(dates.DIR / "verified", "calendar")
    b = rd.read(src, "formal")
    q = pd.concat([a, b], ignore_index=True)
    records = formal_records(q)
    wide = formal_records(q, True)
    grants = rd.read(src, "grants")
    grants["close_seen"] = [
        rd.embargo(d, v)
        for d, v in zip(grants.disclosed, grants.close_seen, strict=True)
    ]
    audit = []
    products = {"formal": records, "wide": wide, "grants": grants, "terms": terms}
    cols = [
        "code",
        "kind",
        "due",
        "disclosed",
        "key",
        "origin",
        "close_seen",
        "open_seen",
        "close_last",
        "open_last",
        "close_proof",
        "open_proof",
    ]
    for i, rule in enumerate(RULES):
        x = periods(terms, records, rule)
        products[str(i)] = x[cols]
        audit.append(
            dict(
                scenario=i,
                name=rule.label,
                provider=rule.provider,
                days=rule.post,
                radius=rule.radius,
                broad=rule.broader,
                origins="|".join(rule.origins),
                items=len(x),
                close=int(x.close_proof.ne("").sum()),
                morning=int(x.open_proof.ne("").sum()),
            )
        )
    products["scenarios"] = pd.DataFrame(audit)
    for n, v in products.items():
        table(DIR / (n + ".csv"), v)
    dump(
        DIR / "audit.json",
        dict(
            official=len(records),
            wider=len(wide),
            terms=len(terms),
            early_grants=len(grants),
            source=digest(__file__),
            dependencies={
                root.name: digest(root / "audit.json")
                for root in (src, ROOT, dates.DIR / "verified")
            },
            files={f + ".csv": digest(DIR / (f + ".csv")) for f in products},
        ),
    )
    print(len(records), len(wide), len(terms), len(grants), flush=True)
    print(
        products["scenarios"].iloc[:, [0, 1, 7, 8, 9]].to_string(index=False),
        flush=True,
    )


def extra_grants(p, baseline):
    q = rd.read(DIR, "grants")
    require(q.estimated.isin(["False", "True"]).all(), "授予时点不明")
    q["estimated"] = q.estimated.eq("True")
    yield baseline[0]
    for i, (close, pre) in enumerate(baseline[1:]):
        x, y = ec.periods(p, q, both=True, uncertain=i == 1)
        yield close | x, pre | y


def masks(p, old, selected):
    legal = tuple(
        rd.case_flags(p, rd.read(ROOT, v)) for v in ("close_seen", "open_seen")
    )
    firm = flags(p, official(rd.read(DIR, "formal")))
    wide = flags(p, official(rd.read(DIR, "wide")))
    for i in selected:
        rule = RULES[i]
        if i == 0:
            yield i, old
            continue
        issue = flags(p, rd.read(DIR, str(i)))
        release = wide if rule.broader else firm
        combined = [u | v | z for u, v, z in zip(legal, release, issue, strict=True)]
        if rule.provider:
            for j in range(2):
                combined[j] |= old[j]
        yield i, tuple(combined)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("task", choices=["initial", "prepare"])
    args = cli.parse_args()
    init()
    initial() if args.task == "initial" else prepare()


if __name__ == "__main__":
    main()
