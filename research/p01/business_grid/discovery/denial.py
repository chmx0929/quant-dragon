"""按时点识别发行人的否定性答复，用作保守弃权和压力测试。"""

import re
import json
from hashlib import sha256
from time import perf_counter

import numpy as np
import pandas as pd

from . import answers, company_claims as cc, guarded
from .common import init, table, digest, dump
from ..settings import require

DIR = guarded.DIR / "denial_reviewed"
NEGATIVE = re.compile(
    r"暂无|尚无|暂时无|未有|尚未|没有|未能|未曾|并无|从未|未向|不涉及|无此|无相关|不生产|不属于|不提供|未涉及|不从事|未运用|不具备|未应用|无直接|没有相关|未开展|已终止|已停止|不再从事"
)
# 只在同一短句中，否定词之后紧接业务对象或其应用场景。
LEFT = re.compile(
    r"(?:暂无|尚无|暂时无|未有|尚未|没有|无|不|未|并无|从未|不再)"
    r"(?:产品|业务|技术|项目|直接|间接|相关|任何|涉及|用于|应用于|运用于|向|为|开展|从事|布局|供应|参与|交付|应用|在|涉及到|进入|生产|销售|提供|有|与|到|于|研发|的){1,6}$"
)
RIGHT = re.compile(
    r"^(?:类|的|方面|领域|业务|项目|产品|相关|设备|技术|方面的|目前|并|暂时|暂|均|尚){0,6}(?:没有|不涉及|尚未生产|尚未应用|暂无|已终止|已停止|并无|未涉及|无相关|无此)"
)
UNCLEAR = re.compile(
    r"未披露|不便|不确定|不能|不代表|尚需|无重大|没有重大|暂无应|未达到|是否|不会|无须|无影响|暂无计划披露|暂无数据|无法|没有收到|不排除|未发现|尚未公告|并无变化|暂无变化"
)
GENERIC = re.compile(
    r"(?:公司|我司|集团|我们|本公司|相关产品)(?:目前|暂时|尚|暂|现阶段|当前|至今|现有|暂时性|均|暂未){0,3}(?:没有|暂无|未有|尚无|无|暂时无|并无|不涉及|未涉及|未开展|尚未涉足|未布局|不从事|不具备)(?:该|此|上述|您提及的|相关|该项|这项|此类|您所说的|您所提及|方面的|的|任何){0,6}(?:业务|布局|产品|项目|技术|生产|投资|销售|合作|领域|应用|情况|规划|服务|研发|计划|事项)(?:[，,。.!！、]|$)"
)
QUESTION_EXCLUDE = re.compile(
    r"复牌|股价|市值|转增|权益分派|增持|减持|股东|质押|重组|资产注入|收购|董秘薪酬|并购|涨停|定增|股票代码|送股|回购"
)


def identify(reply, question, lookup):
    a = cc.normal(reply)
    if not NEGATIVE.search(a) or len(a) > 650:
        return {}
    found = {}
    claims = cc.claims(a, lookup)
    for clause in cc.STOP.split(a):
        if not cc.SUBJECT.search(clause) or UNCLEAR.search(clause):
            continue
        for i, word, keys in cc.word_hits(clause, lookup):
            if cc.narrow_event(clause[i + len(word) :]):
                continue
            if LEFT.search(clause[:i]) or RIGHT.search(clause[i + len(word) :]):
                for k in keys:
                    found[k] = (word, "明确对象")
    if not found and len(a) <= 130 and GENERIC.search(a) and not UNCLEAR.search(a):
        q = cc.normal(question)
        if len(q) <= 150 and not QUESTION_EXCLUDE.search(q):
            # 问题只帮助定位唯一对象，永远不能成为肯定证据。
            keys = {k: word for _, word, ids in cc.word_hits(q, lookup) for k in ids}
            if len(keys) == 1:
                k = next(iter(keys))
                if not claims.get(k, (0,))[0] == 2:
                    found[k] = (keys[k], "单项泛指")
    return found


def build():
    lookup = cc.dictionary()
    tick = perf_counter()
    files = pd.read_csv(answers.DIR / "index.csv")
    require(len(files) == 3371 and files.code.is_unique, "答复库存有缺口")
    events = []
    for i, code in enumerate(files.code, 1):
        q = answers.get(code)
        for x in q[q.visible.lt("20261204")].itertuples():
            for k, (word, kind) in identify(x.a, x.q, lookup).items():
                events.append(
                    dict(
                        code=code,
                        visible=x.visible,
                        k=k,
                        status=3,
                        term=word,
                        reply=x.pub_time,
                        hash=sha256(x.a.encode("utf8")).hexdigest()[:24],
                        method=kind,
                    )
                )
        if i % 500 == 0:
            print(i, len(events), round(perf_counter() - tick, 2), flush=True)
    data = pd.DataFrame(events)
    table(DIR / "more.parquet", data)
    f = cc.DIR / "events.parquet"
    info = json.loads((cc.DIR / "evidence.json").read_bytes())
    require(digest(f) == info["sha"], "旧答复信息变化")
    original = pd.read_parquet(f)
    keys = ["code", "visible", "k", "status"]
    new = data.merge(
        original[keys].drop_duplicates().assign(existing=True), on=keys, how="left"
    )
    unique = new[~new.existing.eq(True)].drop(columns="existing")
    table(DIR / "unique.parquet", unique)
    meta = dict(
        matches=len(data),
        extra=unique.method.value_counts().to_dict(),
        source=info["sha"],
        files={k: digest(DIR / k) for k in ("more.parquet", "unique.parquet")},
    )
    dump(DIR / "index.json", meta)
    print(meta, flush=True)


def values(p, z):
    info = json.loads((DIR / "index.json").read_bytes())
    files = [cc.DIR / "events.parquet", DIR / "unique.parquet"]
    for name, value in zip(files, [info["source"], info["files"]["unique.parquet"]]):
        require(digest(name) == value, "答复版本变化")
    old, extra = map(pd.read_parquet, files)
    out = {}
    for name, rows in [
        ("原始", old),
        (
            "明确对象",
            pd.concat([old, extra[extra.method == "明确对象"]], ignore_index=True),
        ),
        ("单项泛指", pd.concat([old, extra], ignore_index=True)),
    ]:
        events = cc.timeline(p, rows)
        for lag in (365, 730, 1460):
            out[name + str(lag)] = cc.lookup(
                events, np.asarray(p.days)[z.t], z.j, z.k, lag
            )
    return pd.DataFrame(out)


def main():
    init()
    build()


if __name__ == "__main__":
    main()
