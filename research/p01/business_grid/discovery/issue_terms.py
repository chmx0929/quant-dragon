"""解析上市和登记原件的时点。实际流通公告日期不参与锁定期推算。"""

import argparse
from collections import Counter
from datetime import datetime
import re
from time import perf_counter
import pandas as pd
from . import issue_docs as iss, optical, vesting, pool, nested
from .common import init, digest, table, dump
from ..settings import require

DIR = iss.DIR / "terms"
STAMP = re.compile(
    r"(?<!\d)(20\d\d)(?:年|[./-])([01]?\d)(?:月|[./-])([0-3]?\d)(?:日|号|(?!\d))"
)
COUNT = re.compile(
    r"(?<![0-9零〇一二三四五六七八九十百])(\d{1,2}|[一二三四五六七八九十]{1,3})个?月(?![0-9])"
)
NOT_ISSUER = re.compile(
    r"子公司|参股|关于.{2,30}公司首次公开|联营|参投|投资标的|被投企业|股东公司|对外投资"
)
NOT_STOCK = re.compile(
    r"转债|债转股|重整投资|资金用途|复牌|更改名称|风险提示|股票交易异常|股权分置|配股|H股配售|质押|员工持股|回购|限制性股票|股票期权"
)
RELEASE = re.compile(
    r"限售.{0,10}股.{0,8}上市|限售.{0,6}上市流通|解禁|上市流通.{0,4}公告|网下配售|延迟流通"
)
DENY = re.compile(
    r"减持新规|减持计划|不减持|股价|收盘价|发行价|延长|自动续期|增持计划|工作日|受理日|注册批复|审核通过|连续[0-9]{1,3}个交易日"
)
ANCHORED = re.compile(
    r"(?:上市|登记|发行|交割|取得股份|交易|新增股份|股权过户|完成).{0,19}(?:之日|起|后|完成日|结束日)"
)
LIMIT = re.compile(
    r"锁定|限售|不(?:得|予|可|进行)?(?:转让|上市|交易|上市交易|出售|委托他人管理)|禁止转让|不得减持|不可交易|不通过.{0,6}交易|上市流通|限期不得"
)
TERM = re.compile(
    r"(?:新增|认购|获配|其持有|本次|非公开|配售|限售|锁定).{0,15}(?:股票|股份|发行|限售|锁定|个月)"
)
SKIP_TITLE = re.compile(
    r"法律意见|独立财务顾问|保荐|公告书披露|补充意见|关于.{0,10}申请|股东大会资料|交易所问询|预案|意向|提示性公告|核查意见|拟申请|拟发行|专项核查"
)


def as_months(code):
    if code.isdecimal():
        return int(code)
    digits = "零一二三四五六七八九"
    if "十" not in code:
        return digits.find(code) if len(code) == 1 else -1
    left, _, right = code.partition("十")
    if len(left) > 1 or len(right) > 1 or "十" in right:
        return -1
    return (digits.find(left) if left else 1) * 10 + (
        digits.find(right) if right else 0
    )


def valid_date(m):
    try:
        return datetime(*map(int, m.groups())).strftime("%Y%m%d")
    except ValueError:
        return ""


def category(title):
    if NOT_ISSUER.search(title) or NOT_STOCK.search(title) or SKIP_TITLE.search(title):
        return "排除"
    if re.search(
        r"延长.{0,9}(?:锁定|限售)|追加.{0,6}(?:锁定|限售)|延长.{0,3}承诺", title
    ):
        return "延长"
    if RELEASE.search(title):
        return "流通"
    if re.search(r"首次公开发行|首次公开.*上市|发行人民币普通股并上市", title):
        return "首发"
    if re.search(r"购买资产|吸收合并|重组|配套资金|重整计划执行完毕", title):
        return "重组"
    if re.search(
        r"上市公告书|发行结果|上市报告书|特定对象发行|非公开发行|股份登记|上市情况报告书|新增股份|发行情况报告|股本变动|股份锁定承诺|关于股份锁定期|受让股票锁定|股份限售承诺",
        title,
    ):
        return "再融资"
    return "其他"


def stamp_class(left, right, cycle):
    if re.search(
        r"(?:预计|可|本次|解除|限售股).{0,12}(?:流通日|流通时间|解除限售日期|可上市交易时间|可上市日期|可流通时间|上市流通.{0,3}日期|解禁日期|上市流通时间).{0,13}$",
        left,
    ):
        return "明示", 9
    if cycle == "延长":
        if re.search(
            r"(?:锁定|限售|延长|承诺期).{0,49}(?:至|截止|到|为止|结束日期|届满日期).{0,3}$",
            left,
        ):
            return "延期截止", 8
        return "", 0
    if re.search(r"审议|上市委员会|注册|批准|核准|董事会|施行|股东大会", left[-18:]):
        return "", 0
    if re.search(
        r"(?:上市日期|上市日(?!期)|上市时间|上市交易时间|上市交易日期|上市首日|上市之日|起始上市日).{0,15}$",
        left,
    ):
        return "上市", 8
    if re.search(
        r"^.{0,9}(?:在)?(?:上海|深圳|深交所|上交所|证券交易所).{0,18}上市", right
    ) or re.search(r"^\(?上市首日", right):
        return "上市", 7
    if re.search(
        r"^(?:起|在|已|,|为|办理完毕|完成|办理完成|本次|取得|中国).{0,35}(?:登记结算.{0,40}(?:办理|登记|托管)|新增股份登记|股份登记手续|完成.{0,14}证券登记|股份完成登记|办理.{0,15}登记)",
        right,
    ):
        return "登记", 7
    if re.search(r"登记(?:完成|托管)?(?:日期|时间|日).{0,8}$", left) or (
        re.search(r"(?:新增股份|发行股票|股份已|本次发行).{0,13}$", left)
        and re.search(r"^.{0,32}(?:登记|托管)", right)
    ):
        return "登记", 6
    if re.search(r"(?:股份|股票|证券).{0,10}登记", left) and re.search(
        r"^.{0,10}(?:出具|受理|中国证券登记)", right
    ):
        return "受理", 3
    return "", 0


def locks(left, right):
    # 同一条承诺，不把价格触发的延长月数当作原始期限。
    a = re.split(r"[。；;！？]", left)[-1]
    c = re.split(r"[。；;！？]", right)[0]
    window = a[-42:] + c[:30]
    if re.search(r"(?:自动|相应|再次)?延长.{0,9}$", a) or re.search(
        r"(?:届满后|届满之日起|期满后|解禁后).{0,10}$", a
    ):
        return False
    if re.search(
        r"质押|担保|承销|担任|缴款|资金使用|任职|核准文件|受理后|减持价格|交易日前",
        a[-22:],
    ):
        return False
    if re.search(
        r"(?:限售|锁定)(?:期|期限|安排|时间|期为|期是)?.{0,9}$", a
    ) and not DENY.search(a[-15:]):
        return True
    if not ANCHORED.search(a[-45:]) or DENY.search(a[-26:]):
        return False
    return bool(
        LIMIT.search(window)
        or re.search(r"^.{0,6}(?:内|期限).{0,20}(?:不得|不转让|不上市)", c)
        or TERM.search(a[-38:])
        and re.search(r"^(?:内|不得|届满|后|之内)", c)
    )


def parse(pages, kind, ann, listed):
    roots = []
    periods = {}
    absolute = {}
    lower = pool.plus(ann, -60)
    upper = pool.plus(ann, 24)
    for n, page in enumerate(pages, 1):
        for m in STAMP.finditer(page):
            day = valid_date(m)
            if not day or day < lower:
                continue
            left = page[max(0, m.start() - 65) : m.start()]
            right = page[m.end() : m.end() + 92]
            token, weight = stamp_class(left, right, kind)
            if not token:
                continue
            if token in ("明示", "延期截止"):
                if day >= ann and day <= pool.plus(ann, 366 * 10):
                    absolute.setdefault(day, (n, token))
            elif lower <= day <= upper:
                if token == "上市" and day >= ann:
                    weight += 2
                roots.append((weight, day, n, token))
        if kind in ("延长", "流通"):
            continue
        for m in COUNT.finditer(page):
            v = as_months(m[1])
            if not 3 <= v <= 120:
                continue
            a = page[max(0, m.start() - 62) : m.start()]
            b = page[m.end() : m.end() + 55]
            if locks(a, b):
                periods.setdefault(v, n)
    rows = [
        dict(
            due=day,
            months=0,
            start="",
            origin=origin,
            start_page=page,
            term_page=page,
            estimated=False,
        )
        for day, (page, origin) in absolute.items()
    ]
    # 首发日期必须已上市可见，不从公司档案直接回填到上市以前。
    if kind == "首发" and listed and lower <= listed <= upper:
        roots.append((15, listed, 0, "首发上市"))
    if roots:
        rating = Counter()
        for weight, day, n, token in roots:
            rating[day] += 1
        roots.sort(key=lambda a: (-a[0], -rating[a[1]], a[2], a[1]))
        weight, root, pageno, token = roots[0]
    else:
        root, pageno, token = ann, 0, "披露日近似"
    for months, page in sorted(periods.items()):
        rows.append(
            dict(
                due=vesting.date_plus(root, months),
                months=months,
                start=root,
                origin=token,
                start_page=pageno,
                term_page=page,
                estimated=token in ("受理", "披露日近似"),
            )
        )
    return rows


def process(x, listed):
    info = vesting.common(x)
    kind = category(x.title)
    if kind in ("其他", "排除"):
        return [], dict(**info, kind=kind, reading="不使用", rows=0)
    pages, reader = optical.text(x)
    raw = parse(pages, kind, x.ann_date, listed) if pages else []
    records = []
    for row in raw:
        item = dict(**info, kind=kind, key=x.key, reading=reader, **row)
        if row["origin"] == "首发上市":
            item["close_seen"] = max(item["close_seen"], listed)
            item["open_seen"] = max(item["open_seen"], listed)
        if item["due"] >= min(item["close_seen"], item["open_seen"]):
            records.append(item)
    return records, dict(**info, kind=kind, reading=reader, rows=len(records))


def calculate(documents, master, destination):
    rows = []
    blocks = []
    tick = perf_counter()
    for i, x in enumerate(documents.itertuples(), 1):
        reported = master[x.ts_code][1]
        out, mark = process(x, reported)
        rows.extend(out)
        blocks.append(mark)
        if i % 500 == 0:
            print(i, len(rows), round(perf_counter() - tick, 1), flush=True)
    results = pd.DataFrame(rows)
    summary = pd.DataFrame(blocks)
    require(
        len(results) > 0
        and (results.open_seen >= results.disclosed).all()
        and (results.close_seen >= results.disclosed).all(),
        "无效可见日期",
    )
    table(destination / "calendar.csv", results)
    table(destination / "documents.csv", summary)
    dump(
        destination / "audit.json",
        dict(
            items=len(summary),
            rows=len(results),
            files={
                f: digest(destination / f) for f in ("calendar.csv", "documents.csv")
            },
        ),
    )
    print(
        summary.assign(present=summary.rows.gt(0))
        .groupby("kind")
        .agg({"rows": "size", "present": "sum"}),
        flush=True,
    )
    print(results.origin.value_counts().to_dict(), flush=True)


def main():
    from ..peers import load_panel

    init()
    cli = argparse.ArgumentParser()
    cli.add_argument("--progress", action="store_true")
    opt = cli.parse_args()
    path = iss.DIR
    settings = dict(dtype=str, keep_default_na=False)
    if opt.progress:
        x = pd.read_csv(path / "titles.csv", **settings).merge(
            pd.read_csv(path / "progress.csv", **settings), on="key"
        )
    else:
        x = pd.read_csv(nested.read(path, "documents.csv"), **settings)
    p = load_panel()[0]
    master = p.master["stocks"]
    del p
    calculate(x, master, DIR / "provisional" if opt.progress else DIR)


if __name__ == "__main__":
    main()
