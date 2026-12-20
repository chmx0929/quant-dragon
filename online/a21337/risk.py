"""已知在查事项及限售股风险。保留多个主体，标题中的“结案”不能自动解除另一宗案件。"""

from __future__ import annotations
from collections import Counter, defaultdict
from datetime import datetime
import json
import hashlib
import re

import pandas as pd

from config import a21337 as cfg, a21337_gh45 as active
from . import disclosure
from .provider import CACHE, ROOT, SH, InputError, add, date, query, check, store

DATA = ROOT / "config/a21337_data"
REGULATOR = re.compile("证监|证券监督|派出机构|证券监管")
UNRELATED = re.compile(
    "刑事|破产|法院|仲裁|公安|反垄断|经营者集中|检察|民事|诉讼|起诉|纪律审查|盗窃"
)
OPEN = re.compile("立案|涉嫌.{0,16}(?:违法|违规).{0,10}调查|调查通知")
END = re.compile(
    "结案通知|行政处罚决定书|不予行政处罚|终止调查|撤销立案|调查终结|不予处罚决定"
)
NO_END = re.compile("尚未|仍未|未收到|未结案|未取得|事先告知")
UNLOCK = re.compile(
    "解除限售|解锁条件|解除限.*成就|授予完成|登记完成|限售.*上市流通|限售.*解禁"
)
MAIN = re.compile(r"^(?:60[0135]\d{3}\.SH|00[0123]\d{3}\.SZ)$")


def resource(key):
    raw = (DATA / (key + ".json")).read_bytes().replace(b"\r\n", b"\n")
    check(hashlib.sha256(raw).hexdigest() == cfg.SEEDS[key], key + " 起点校验失败")
    return json.loads(raw)


def categorise(title):
    if UNLOCK.search(title):
        return "unlock"
    if UNRELATED.search(title) and not REGULATOR.search(title):
        return ""
    if (
        END.search(title)
        and not NO_END.search(title)
        and not re.search("新立案|再次立案|另案立案", title)
    ):
        return "review"
    if (
        OPEN.search(title) or re.search("行政处罚事先告知|拟行政处罚", title)
    ) and not re.search("不予立案|未被立案|未立案", title):
        return "case"
    return ""


def live_category(title):
    """初筛后仅剔除标题已清楚指向商品调查或工商登记的误报。模糊事项继续待核。"""
    title = disclosure.compact(title)
    group = categorise(title)
    if not group and disclosure.additional(title):
        group = "unlock"
    if group == "unlock" and disclosure.only_cancelled(title):
        return ""
    if (
        group == "case"
        and not REGULATOR.search(title)
        and re.search("反倾销|反补贴|关税同盟", title)
    ):
        return ""
    if (
        group == "unlock"
        and re.search("工商.{0,10}登记完成|工商登记.{0,6}完成", title)
        and not re.search("股权激励|限售|解锁|授予|限制性股票|上市流通", title)
    ):
        return ""
    return group


def active_categories(title):
    """并列出现调查和解禁时分别阻断，避免一份复核意见错误清除另一项风险。"""
    cleaned = disclosure.compact(title)
    kinds = []
    first = live_category(cleaned)
    if first:
        kinds.append(first)
    if (
        first != "unlock"
        and disclosure.additional(cleaned)
        and not disclosure.only_cancelled(cleaned)
    ):
        kinds.append("unlock")
    if (
        first != "case"
        and REGULATOR.search(cleaned)
        and re.search(
            "立案告知书|立案调查通知书|新增立案|被立案|再次立案|另案立案|行政处罚事先告知",
            cleaned,
        )
        and not re.search("不予立案|未被立案|未立案", cleaned)
    ):
        kinds.append("case")
    return kinds


def float_pages(pro, fields, *, widths=(10000, 8000), overlap=64, **kw):
    """解禁按股东分行，单只股票同一天也会超过一万行。核对跨页计数及两种切页的事件全集。"""
    check(0 < overlap < widths[1] < widths[0] <= 10000, "解禁分页参数异常")

    def events(frame):
        # 同一事件的股东次序无需相同。事件的主键和每键总记录数必须保持一致。
        return Counter(
            frame[["ts_code", "ann_date", "float_date"]].itertuples(
                index=False, name=None
            )
        )

    def collect(width):
        offset = 0
        blocks = []
        previous = None
        for _ in range(100):
            part = query(
                pro,
                "share_float",
                fields,
                optional=True,
                limit=width,
                offset=offset,
                **kw,
            )
            check(
                len(part) <= width and part.ts_code.notna().all(),
                "解禁记录缺代码或响应超出单页限制",
            )
            if previous is None:
                blocks.append(part)
            else:
                check(
                    len(part) >= overlap
                    and events(previous.tail(overlap)) == events(part.head(overlap)),
                    "解禁分页交界记录不连续，暂停新增并重拉",
                )
                check(
                    not previous.equals(part) or len(events(part)) == 1, "解禁重复分页"
                )
                blocks.append(part.iloc[overlap:])
            if len(part) < width:
                return pd.concat(blocks, ignore_index=True) if len(blocks) > 1 else part
            previous = part
            offset += width - overlap
        raise InputError("解禁分页未结束")

    first = collect(widths[0])
    if len(first) >= widths[0]:
        confirm = collect(widths[1])
        check(
            len(first) == len(confirm) and events(first) == events(confirm),
            "解禁分页核对不一致，暂停新增并重拉",
        )
    return first


def pages(pro, api, fields, **kw):
    """公告按证券组分页，解禁按重叠区间和两种页宽复核，均不依赖组内次序。"""
    if api == "share_float":
        return float_pages(pro, fields, **kw)
    check(api == "anns_d", "不支持的公告来源")
    page_size = 2000
    blocks = []
    offset = 0
    boundary = None
    previous = None
    for _ in range(100):
        part = query(
            pro, api, fields, optional=True, limit=page_size, offset=offset, **kw
        )
        check(len(part) <= page_size, api + " 超过单页上限")
        check(previous is None or not part.equals(previous), api + " 重复分页")
        if boundary is not None:
            check(
                not part.empty and part.ts_code.iloc[0] == boundary,
                "公告跨页代码不连续，暂停新增并重拉",
            )
        if len(part) < page_size:
            if boundary is not None:
                check(part.ts_code.is_monotonic_decreasing, "公告分页次序异常")
            return pd.concat([*blocks, part], ignore_index=True) if blocks else part
        previous = part
        check(
            "ts_code" in part and part.ts_code.is_monotonic_decreasing,
            "公告代码缺失、次序改变或重复分页",
        )
        boundary = part.ts_code.iloc[-1]
        part = part.loc[part.ts_code != boundary]
        check(not part.empty, "单一公司占满公告页或重复分页")
        offset += len(part)
        blocks.append(part)
    raise InputError(api + " 分页未结束")


def disclosures(pro, day):
    news = pages(pro, "anns_d", "ts_code,ann_date,title,rec_time", ann_date=day)
    check(
        news.ann_date.eq(day).all()
        and news.title.notna().all()
        and news.ts_code.notna().all(),
        "公告日期或标题异常",
    )
    rows = set()
    for r in news.itertuples():
        if MAIN.fullmatch(r.ts_code):
            for kind in active_categories(r.title):
                rows.add((r.ts_code, day, kind, r.title))
    return dict(day=day, source_rows=len(news), news=sorted(rows))


def releases(pro, start, end):
    """三自然日分块，同时应对集中解禁日超过单页上限。"""
    result = set()
    count = 0
    d = start
    while d <= end:
        stop = min(end, add(d, 2))
        part = pages(
            pro,
            "share_float",
            "ts_code,ann_date,float_date,float_ratio",
            start_date=d,
            end_date=stop,
        )
        check(
            part.float_date.between(d, stop).all()
            and part.ann_date.str.fullmatch(r"\d{8}", na=False).all(),
            "解禁公告区间或披露日异常",
        )
        count += len(part)
        for r in part.itertuples():
            if MAIN.fullmatch(r.ts_code):
                result.add((r.ts_code, r.ann_date, r.float_date))
        d = add(stop, 1)
    check(count > 0 and len(result) > 0, "未来 30 日解禁源空白")
    return sorted(result)


def issuer_check(pro, code, day):
    """仅对昨晚已选定的单只股票反向核验。逐日公告与逐股公告都不能抵销另一来源的风险。"""
    check(MAIN.fullmatch(code) and day >= cfg.PREVIOUS_DAY, "盘前单股复核范围异常")

    def filings(first, last):
        q = query(
            pro,
            "anns_d",
            "ts_code,ann_date,title,rec_time",
            optional=True,
            ts_code=code,
            start_date=first,
            end_date=last,
            limit=1900,
        )
        check(
            q.ts_code.eq(code).all()
            and q.ann_date.between(first, last).all()
            and q.title.notna().all()
            and len(q) <= 1900,
            "单股公告代码、日期或记录数异常",
        )
        if len(q) < 1900:
            return q
        check(first < last, "单股单日公告满页，暂停新买并人工核对")
        mid = add(first, (date(last) - date(first)).days // 2)
        return pd.concat(
            [filings(first, mid), filings(add(mid, 1), last)], ignore_index=True
        )

    q = filings(cfg.ORIGIN, day)
    news = {
        (code, x.ann_date, kind, x.title)
        for x in q.itertuples()
        for kind in active_categories(x.title)
    }
    end = add(day, cfg.UNLOCK_DAYS)
    lockup = float_pages(
        pro,
        "ts_code,ann_date,float_date,float_ratio",
        ts_code=code,
        start_date=day,
        end_date=end,
    )
    check(
        lockup.ts_code.eq(code).all()
        and lockup.float_date.between(day, end).all()
        and lockup.ann_date.str.fullmatch(r"\d{8}", na=False).all(),
        "单股解禁日期或股票不匹配",
    )
    targets = {
        (code, x.ann_date, x.float_date)
        for x in lockup.itertuples()
        if x.ann_date <= day
    }
    return dict(
        code=code,
        day=day,
        announcements=len(q),
        news=sorted(news),
        unlocks=sorted(targets),
    )


def merge_issuer(feed, extra):
    """只做并集。日查缺失、迟报或单股接口未返回，都不能消掉另一份证据。"""
    day = feed["day"]
    check(
        feed["phase"] == "morning"
        and extra["day"] == day == feed["through"]
        and MAIN.fullmatch(extra["code"]),
        "单股交叉复核时点异常",
    )
    output = {**feed, "issuer": extra}
    for key in ("news", "unlocks"):
        rows = {tuple(item) for item in extra[key]}
        check(all(item[0] == extra["code"] for item in rows), "单股复核存在其他证券")
        output[key] = sorted({tuple(item) for item in feed[key]} | rows)
    return output


def load_risk(pro, cal, phase, cache=CACHE, candidates=()):
    """从上个交易日起重拉，覆盖周末与长假中新增或晚到的风险公告。更早日期须验证摘要。"""
    day = cal["day"]
    check(
        phase in ("morning", "close") and day >= cfg.PREVIOUS_DAY,
        "风险请求日期或阶段越界",
    )
    news = []
    total = 0
    d = cfg.ORIGIN
    while d <= day:
        # 21 日仍需重查上周五晚到公告，新的滚动缓存不得覆盖交接原件。
        current = day >= active.EFFECTIVE and d >= active.FIRST_RUN
        root = cache / active.VERSION if current else cache
        path = root / "notices" / (d + ".json")
        if d < cal["previous"] and path.exists():
            block = json.loads(path.read_bytes())
            checksum = block.pop("sha256")
            check(checksum == _digest(block) and block["day"] == d, "公告缓存损坏 " + d)
        else:
            block = disclosures(pro, d)
            block["fetched"] = datetime.now(SH).isoformat()
            store(path, {**block, "sha256": _digest(block)})
        if d >= cal["previous"]:
            total += block["source_rows"]
        if d in (cal["previous"], day) and (d != day or phase == "close"):
            check(block["source_rows"] > 0, d + " 交易日公告异常为空")
        news.extend(block["news"])
        d = add(d, 1)
    check(total > 0, "近期公告不可用")
    through = cal["next"] if phase == "close" else day
    begin = add(day, 1) if phase == "close" else day
    floats = releases(pro, begin, add(through, cfg.UNLOCK_DAYS))
    result = dict(
        day=day,
        phase=phase,
        through=through,
        news=news,
        unlocks=[row for row in floats if row[1] <= day],
        manual_reviews=json.loads((DATA / "reviews.json").read_bytes()),
    )
    if candidates:
        check(phase == "morning" and len(candidates) == 1, "盘前只能复核原定一只候选")
        result = merge_issuer(result, issuer_check(pro, candidates[0], day))
    return result


def _digest(obj):
    return hashlib.sha256(
        json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf8")
    ).hexdigest()


def incident(code, start, title, party=""):
    return _digest([code, start, title, party])[:16]


def screen(feed, *, seed=None, reviews=None):
    """返回逐股拒绝理由和待核对清单。已实际收到的当日风险即纳入，放行必须有逐项证据。"""
    default_seed = seed is None
    seed = resource("risk") if default_seed else seed
    day = feed["day"]
    date(day)
    through = feed["through"]
    check(seed["asof"] == cfg.ORIGIN <= day <= through, "风险快照日期不符")
    phase = feed["phase"]
    morning = phase == "morning"
    check(
        (morning and day == through) or (phase == "close" and day < through),
        "风险时点不符",
    )
    cut = day + ("0900" if morning else "2000")
    # 离线重算必须采用当日封存的人工核验清单，不能以后补的意见改写历史。
    if reviews is None:
        reviews = feed.get("manual_reviews")
    if reviews is None:
        reviews = json.loads((DATA / "reviews.json").read_bytes())
    decisions = {}
    seen = set()
    for r in reviews:
        stamp = r["known_at"]
        check(
            datetime.strptime(stamp, "%Y%m%d%H%M").strftime("%Y%m%d%H%M") == stamp
            and r["source"].strip()
            and MAIN.fullmatch(r["code"])
            and r["id"] not in seen,
            "人工事件核验缺少证据、时间、证券代码或重复",
        )
        seen.add(r["id"])
        if stamp <= cut:
            decisions[r["id"]] = r
    reasons = defaultdict(set)
    pending = {}

    def flag(code, start, title, kind, party=""):
        key = incident(code, start, title, party)
        if key in decisions:
            item = decisions[key]
            check(
                item["code"] == code and item["known_at"][:8] >= start,
                "人工核验和事件不匹配",
            )
            if item.get("windows"):
                check(
                    kind == "限售公告待核" and not item.get("resolved"),
                    "仅限售事项可按核实窗口处理",
                )
                for lo, hi in item["windows"]:
                    check(date(lo) <= date(hi), "复核解禁窗口倒置")
                    if lo <= through and day <= hi:
                        reasons[code].add("复核解禁窗口")
            else:
                check(item.get("resolved") is True, "事件解除缺少确认")
            return
        reasons[code].add(kind)
        pending[key] = [code, start, title, party]

    for code, start, party, title in seed["cases"]:
        if start <= day:
            flag(code, start, title, "在查", party)
    if default_seed and day >= cfg.PREVIOUS_DAY:
        # 旧案补查独立存档，不能回写 v1 交接快照或推定已结案。
        historical = resource("prior")
        check(
            historical["asof"] == cfg.ORIGIN
            and historical["through"] == cfg.ORIGIN
            and historical["type"] == "historical_pending",
            "历史待核底表日期或类型异常",
        )
        for code, start, title in historical["pending"]:
            check(
                start <= historical["through"] and MAIN.fullmatch(code),
                "历史调查底表记录越界",
            )
            flag(code, start, title, "历史调查待核", "早期公告")
    for code, lo, hi in seed["windows"]:
        if lo <= through and day <= hi:
            reasons[code].add("已核验限售窗口")
    begin = day if morning else add(day, 1)
    stop = add(through, cfg.UNLOCK_DAYS)
    for code, ann, target in [*seed["unlocks"], *feed["unlocks"]]:
        if ann <= day and begin <= target <= stop:
            reasons[code].add("临近解禁")
    review = []
    for code, d, kind, title in feed["news"]:
        check(cfg.ORIGIN <= d <= day, "公告日期越界")
        if kind == "case":
            flag(code, d, title, "新增立案")
        elif kind == "unlock":
            flag(code, d, title, "限售公告待核", "限售")
        elif kind == "review":
            review.append([code, d, title])
        else:
            check(False, "未知公告类型")
    return dict(
        blocked={c: sorted(v) for c, v in sorted(reasons.items())},
        pending=pending,
        closing=review,
    )
