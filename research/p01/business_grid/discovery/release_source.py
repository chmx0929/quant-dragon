"""从公司全部历史公告核对正式流通时间。分开归档，避免训练依赖事后解禁日。"""

import argparse
import sys
import re
import hashlib
from time import perf_counter
from unittest.mock import patch
import pandas as pd
from . import (
    issue_docs as iss,
    issue_extra as ix,
    issuer_titles as titles,
    nested,
    optical,
    issue_validate as v,
)
from .common import init, table, digest, dump
from ..settings import OUT, require

DIR = iss.DIR / "release"
INCLUDE = re.compile(
    r"解除限售|解除股份限售|上市流通|流通上市|解禁|限售.{0,10}(?:上市|流通|解除|解锁)|解锁.{0,8}(?:流通|上市|提示性公告)|可上市交易|有限售条件流通股.{0,10}上市|股份上市.{0,6}提示性|限售.{0,10}(?:提前|推迟|延期|变更)|流通日期.{0,12}调整|限售部分.{0,8}流通"
)
NOISE = re.compile(
    r"核查|意见|顾问|监事|律师|独董|独立董事|议案|保荐|总结|受理|回购|质押|专项|问询|减持|审计|风险|估值|偿还|法律|会计师|关于申请|发行前|条件成就|股东大会通知|融资融券|半年报|年度报告|计划草案|期权行权价格|激励计划修订|公开发行可转换|可转债|存托凭证|员工持股计划解锁|限售股出借|募集资金|内幕信息|上市申请书|限售股协议转让|网站|股权登记日|债券|公司债|情况汇报|上市保荐书"
)
RETURN = re.compile(
    r"限售股上市流通|解除限售暨上市|解除限售.*?上市流通|(?:解禁|解锁).{0,4}(?:后|并|暨|及)?上市|股份流通提示"
)
BLOCK = re.compile(
    r"核查|意见|顾问|律师|独董|独立董事|保荐|法律|会计师|监督委员会|财务报告|审阅|免责|融资融券"
)


def check(frame):
    text = frame.title.fillna("")
    approved = text.str.contains(INCLUDE)
    return frame[
        approved
        & (
            ~text.str.contains(NOISE)
            | text.str.contains(RETURN) & ~text.str.contains(BLOCK)
        )
    ].copy()


def inventory():
    tic = perf_counter()
    src = pd.read_csv(nested.read(titles.DIR, "sources.csv"))
    require(len(src) == 3371 and src.absent.sum() == 0, "发行人题名缺失")
    kept = []
    for row in src.itertuples():
        f = titles.DIR / "raw" / (row.code + ".parquet")
        require(digest(f) == row.sha, "题名底稿变化")
        q = pd.read_parquet(f)
        x = q[q.title.fillna("").str.contains("限售|流通|解禁|可上市|解锁|股份上市")]
        kept.append(x)
    q = pd.concat(kept, ignore_index=True).drop_duplicates(ix.COLUMNS)
    x = check(q)
    require(x.ann_date.between(titles.START, titles.END).all(), "流通公告日期越界")
    x["key"] = x.url.map(
        lambda s: hashlib.sha256(
            str(s).replace("http://", "https://").encode()
        ).hexdigest()[:20]
    )
    x["purpose"] = "release"
    x = x.sort_values(["ann_date", "ts_code", "title"], ascending=[False, True, True])
    dst = DIR / "source"
    table(dst / "titles.csv", x)
    table(dst / "unused.parquet", q[~q.index.isin(x.index)])
    dump(
        dst / "audit.json",
        dict(
            total=int(src.kept.sum()),
            names=len(q),
            used=len(x),
            unique=x.key.nunique(),
            issuers=x.ts_code.nunique(),
            files={k: digest(dst / k) for k in ("titles.csv", "unused.parquet")},
        ),
    )
    print(
        len(q),
        len(x),
        x.key.nunique(),
        x.ts_code.nunique(),
        round(perf_counter() - tic, 1),
        flush=True,
    )


def convert(partial):
    sys.path.append(str(OUT / "reader_more"))
    with patch.object(ix, "DIR", DIR):
        src = v.read(DIR, partial)
    if "error" not in src:
        src["error"] = ""
    report = v.verify(src)
    target = DIR / ("checking" if partial else "verified")
    z = report[report.method.eq("无正文")]
    table(target / "documents.csv", report)
    table(target / "unread.csv", z)
    dump(
        target / "audit.json",
        dict(
            status=report.method.value_counts().to_dict(),
            items=len(report),
            missing=len(z),
            files={k: digest(target / k) for k in ("documents.csv", "unread.csv")},
        ),
    )
    print(len(report), report.method.value_counts().to_dict(), len(z), flush=True)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("task", choices=["inventory", "retrieve", "optical", "verify"])
    cli.add_argument("--progress", action="store_true")
    a = cli.parse_args()
    init()
    if a.task == "inventory":
        inventory()
    elif a.task == "retrieve":
        with patch.object(ix, "DIR", DIR):
            ix.fetch()
    elif a.task == "optical":
        args = [sys.argv[0], "--prefix", "release"]
        if a.progress:
            args.append("--progress")
        with patch.object(sys, "argv", args):
            optical.main()
    else:
        convert(a.progress)


if __name__ == "__main__":
    main()
