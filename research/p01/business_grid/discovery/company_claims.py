"""从公司答复提取经营线索与否认。问题本身从来不进入归属和排名。"""

import argparse
from pathlib import Path
from collections import defaultdict
from hashlib import sha256
import json
from time import perf_counter
import re
import unicodedata
import numpy as np
import pandas as pd
from . import answers as ans, mentions
from .common import init, table, dump, digest
from ..settings import require

DIR = ans.DIR / "claims_reviewed"
NO = re.compile(
    r"(?:没有|并无|尚无|暂时无|暂无|未有|目前无|并未|不曾|从未|未曾|不|无|未)(?:直接|间接|相关|从事|涉足|参与|经营|开展|布局|进入|接触|供应|提供|生产|研发|开发|拥有|涉及|应用|销售|合作|覆盖|代理|投资|签署|与|该|此)|无关|不属于|未形成|未实现|尚无|暂无|无此|终止|已停止|已经停止|停止运营|下线|停服|不再|没有.*业务"
)
RESERVE = re.compile(
    r"拟|预计|目标|计划|在谈|论证|规划|可行性|意向|洽谈|不便|敬请|请以|假设|可能|潜在|有望|机会|未来|前景|关注|尝试|探索|储备|前期|筹建|立项|研发阶段|希望|争取|尚待|或将|有待|建议|非公司|非本公司|是否"
)
OTHER = re.compile(
    r"参股|股东|控股方|投资项目|基金|合伙企业|供应商的|客户的客户|兄弟公司|实际控制人|财务投资|理财|员工|职工|养老保险|基本养老|养老金|社会保险|股价|二级市场|保持关注|下游行业|采购原料|金融资产"
)
BUSINESS = re.compile(
    r"量产|供货|交付|供给|供应|在售|产销|销售|投产|在产|生产|运营|制造|主营|营收|营业收入|承接|已签|已应用|已投运|已开展|已建成|订单|推出|批量|在营|代理|配套|供给|提供|客户包括|客户之一|已形成|应用于|用于|覆盖"
)
SUBJECT = re.compile(
    r"公司|我们|我司|本集团|集团下属|本企业|本厂|现有产品|主要产品|目前主营|核心产品"
)
STOP = re.compile(r"[。！!？?；;\n]")
SPACE = re.compile(r"[ \t\u3000]+")
REMOVE = "有限公司|股份公司|本公司|集团|本集团|谢谢|您好|感谢|产品|目前|现在"
CLAIM = ("无依据", "只出现词项", "有业务语境", "否定表述待核")
DENY_LEFT = re.compile(
    r"(?:并未|未|并不|不|没有|暂无|尚无|目前无|暂时无|并无|从未|未曾|未有)"
    r"(?:直接|间接|从事|涉足|参与|经营|开展|布局|进入|接触|供应|生产|研发|拥有|涉及|应用|销售|投资|与|提供|相关|任何|具体|专门|此类|该|到|对|有|的|过){0,4}$"
)
DENY_RIGHT = re.compile(
    r"^(?:相关|的|产品|业务|项目|服务|领域|目前|已经|已|尚|暂|均|并){0,5}(?:不涉及|未涉及|未开展|已终止|停服|停止运营|无关|未量产)"
)
MAGIC = 10**8

# “未有产品运用于…”中的“用于”不能独立作为肯定。公司只否认参与某一作品时，
# 不能推断其没有整个行业的业务。宽泛否定与问答泛指另作压力测试。
DENY_USE = re.compile(
    r"(?:未有|尚无|暂无|尚未|并无|并未|没有|未|从未|不再|未曾|不涉及)"
    r"(?:任何|相关|此类|该|直接|间接|业务|产品|技术|项目|设备|专门|目前|实际|生产|参与|涉及|使用|供应|用于|应用于|运用于|应用|运用|在|到|向|为|交付|提供|研发|的|于){1,6}$"
)
BLOCK_POSITIVE = re.compile(
    r"并未|尚未|没有|暂无|尚无|未有|未用于|未使用|未运用|不用于|无此|不适用|不具备|无相关|未向"
)


def narrow_event(right):
    return bool(re.match(r"^(?:作品|项目|系列|电影|电视)?[《〈]", right))


def normal(s):
    return SPACE.sub("", unicodedata.normalize("NFKC", str(s))).upper()


def dictionary():
    terms = mentions.words()
    data = defaultdict(set)
    for k, v in terms.items():
        for word in v:
            key = normal(word)
            if len(key) < 2 or key in REMOVE.split("|"):
                continue
            data[key].add(k)
    start = defaultdict(list)
    for keyword in sorted(data, key=lambda z: (-len(z), z)):
        start[keyword[0]].append(keyword)
    return dict(data), dict(start), re.compile("[" + re.escape("".join(start)) + "]")


def word_hits(text, lookup):
    terms, initial, letters = lookup
    for at in letters.finditer(text):
        i = at.start()
        for word in initial[at[0]]:
            if not text.startswith(word, i):
                continue
            end = i + len(word)
            if (
                word[0].isascii()
                and i > 0
                and text[i - 1].isascii()
                and text[i - 1].isalnum()
            ):
                continue
            if (
                word[-1].isascii()
                and end < len(text)
                and text[end].isascii()
                and text[end].isalnum()
            ):
                continue
            yield i, word, terms[word]


def classify(clause, offset, term):
    piece = clause[max(0, offset - 35) : offset + len(term) + 35]
    if OTHER.search(piece):
        return 1
    who = SUBJECT.search(clause)
    left = clause[:offset]
    right = clause[offset + len(term) :]
    if narrow_event(right):
        return 1
    if (
        who
        and (
            DENY_LEFT.search(left) or DENY_RIGHT.search(right) or DENY_USE.search(left)
        )
        and not re.search(r"未披露|尚不能|情况不明|不确定|不便|未能|是否|可能", piece)
    ):
        return 3
    if (
        not who
        or re.search(
            r"投入使用|自用|提升管理|内部管理|融入生产|引入|使用了|价格波动|原材料|融资租赁|设备采购|将加速",
            piece,
        )
        or NO.search(clause)
        or BLOCK_POSITIVE.search(piece)
        or RESERVE.search(piece)
        or not BUSINESS.search(piece)
    ):
        return 1
    return 2


def claims(s, lookup):
    hits = {}
    for clause in STOP.split(normal(s)):
        for i, term, keys in word_hits(clause, lookup):
            status = classify(clause, i, term)
            for k in keys:
                prev = hits.get(k)
                if prev is None or status > prev[0]:
                    hits[k] = (status, term)
    return hits


def scan(rows, lookup):
    records = []
    for r in rows.itertuples():
        labels = claims(r.a, lookup)
        if labels:
            key = sha256(r.a.encode("utf8")).hexdigest()[:24]
            for k, (v, term) in labels.items():
                records.append((r.ts_code, r.visible, k, v, term, r.pub_time, key))
    return pd.DataFrame(
        records, columns=["code", "visible", "k", "status", "term", "reply", "hash"]
    )


def timeline(p, events):
    q = events[events.status.ge(2)].copy()
    q["j"] = q.code.map(p.col)
    q = q[q.j.notna()].copy()
    q["stamp"] = q.visible.astype(np.int64)
    q["key"] = (q.j.to_numpy(np.int64) * 323 + q.k.to_numpy(np.int64)) * MAGIC + q.stamp
    # 同一日同时有肯定与否定时采用否定，后一天才可见。
    return q.sort_values(["key", "status", "reply"]).drop_duplicates("key", keep="last")


def lookup(q, days, j, k, window=730):
    out = np.zeros(len(j), np.int8)
    if not len(q):
        return out
    group = np.asarray(j, dtype=np.int64) * 323 + np.asarray(k, dtype=np.int64)
    end = np.asarray(days, dtype=np.int64)
    dates = np.unique(end)
    limits = (
        (pd.to_datetime(dates.astype(str), format="%Y%m%d") - pd.Timedelta(days=window))
        .strftime("%Y%m%d")
        .astype("int64")
        .to_numpy()
    )
    lower = limits[np.searchsorted(dates, end)]
    # 只查第一个不能使用的时点之前的事件，禁止当日回复反填。
    now = group * MAGIC + end
    field = q.key.to_numpy()
    where = np.searchsorted(field, now) - 1
    pos = where.clip(min=0)
    valid = (where >= 0) & (field[pos] >= group * MAGIC + lower)
    out[valid] = q.status.to_numpy(np.int8)[pos[valid]]
    require((field[pos[valid]] < now[valid]).all(), "答复信息超出信号时点")
    return out


def process(partial=False):
    lookup0 = dictionary()
    tokens = sorted((s, sorted(k)) for s, k in lookup0[0].items())
    coding = sha256(
        Path(__file__).read_bytes().replace(b"\r\n", b"\n")
        + json.dumps(tokens).encode("utf8")
    ).hexdigest()
    ready = ans.DIR / "index.csv"
    if not partial:
        q = pd.read_csv(ready)
        require(
            len(q) == 3371 and q.code.is_unique and "error" not in q, "答复库存不完整"
        )
        files = q.code.to_list()
    else:
        files = sorted(f.stem for f in (ans.DIR / "responses").glob("*.json"))
    parts = []
    checks = []
    start = perf_counter()
    for i, code in enumerate(files, 1):
        source = ans.DIR / "responses" / (code + ".parquet")
        dest = DIR / "indexed" / coding[:12] / (code + ".parquet")
        guard = dest.with_suffix(".json")
        fingerprint = digest(source)
        if guard.is_file():
            old = json.loads(guard.read_bytes())
            require(
                old["source"] == fingerprint and digest(dest) == old["hash"],
                "回复版本变化",
            )
            frame = pd.read_parquet(dest)
        else:
            frame = scan(ans.get(code), lookup0)
            table(dest, frame)
            dump(guard, dict(source=fingerprint, hash=digest(dest)))
        checks.append(dict(code=code, rows=len(frame), sha256=digest(dest)))
        if len(frame):
            parts.append(frame)
        if i % 400 == 0 or i == 50:
            print(i, len(files), round(perf_counter() - start, 1), flush=True)
    all_rows = pd.concat(parts, ignore_index=True)
    prefix = "part_" if partial else ""
    for col in ("status", "k"):
        all_rows[col] = all_rows[col].astype("int16")
    body = DIR / (prefix + "events.parquet")
    table(body, all_rows)
    table(DIR / (prefix + "files.csv"), pd.DataFrame(checks))
    counts = [int((all_rows.status == s).sum()) for s in range(1, 4)]
    result = dict(sources=len(files), hits=counts, sha=digest(body), version=coding)
    dump(DIR / (prefix + "evidence.json"), result)
    print(result, flush=True)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--partial", action="store_true")
    options = cli.parse_args()
    init()
    process(options.partial)


if __name__ == "__main__":
    main()
