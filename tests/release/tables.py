"""使用冻结 CSV 生成 v4 核验摘要。日常检查仅读取原表。"""

import csv
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
REPORT = HERE.parents[1] / "docs/A21337_VALIDATION.md"
ACTIVE = "risk1_ma"


def load(name, keys):
    with (HERE / name).open(encoding="utf8", newline="") as f:
        rows = list(csv.DictReader(f))
    result = {tuple(row[x] for x in keys): row for row in rows}
    assert len(result) == len(rows)
    return result


def cells(r):
    return [
        f"{r['w']}/{r['n']} · {float(r['win']):.2%}",
        f"{float(r['gain']):+,.2%}",
        f"{float(r['dd']):.2%}",
    ]


def render(headers, rows):
    body = [headers, ["---"] + ["---:"] * (len(headers) - 1), *rows]
    assert all(len(x) == len(headers) for x in body)
    return "\n".join("| " + " | ".join(x) + " |" for x in body)


def blocks():
    t = load("outcomes.csv", ("start", "mode", "name"))
    a = load("annual.csv", ("year", "name"))

    def row(k, mode="matched", start="20200101"):
        return cells(t[start, mode, k])

    def pair(title, x, y):
        return [title, *x, *y]

    def combos(first, one, other):
        return [
            first,
            *[
                f"{v} {col}"
                for v in (one, other)
                for col in ("胜笔/平仓 · 胜率", "累计收益", "最大回撤")
            ],
        ]

    main = {
        "v3": "原线上 v3",
        "ma5": "仅动量",
        "dyn12": "仅 12 笔调仓",
        "both": "动量和 12 笔",
        ACTIVE: "**v4 加领涨折让**",
        "risk2_ma": "动量、折让和三窗口投票",
        "discount_ma": "动量、折让和突破止盈",
    }
    years = [
        pair(str(y), cells(a[str(y), "v3"]), cells(a[str(y), ACTIVE]))
        for y in range(2020, 2027)
    ]
    years.append(pair("全段", row("v3"), row(ACTIVE)))
    dates = {
        "20110101": "2011–2016",
        "20170101": "2017 起",
        "20200101": "2020 起",
        "20220101": "2022 起",
        "20240101": "2024 起",
        "20250116": "2025-01-16 起",
    }
    modes = {
        "matched": "主估价",
        "direct_only": "仅直接竞价",
        "one_tick": "两侧各不利 1 分",
        "later": "晚 1 日卖出",
        "locked": "跌停开盘即延卖",
        "adverse": "全日不利估价",
    }
    return dict(
        CENTER=render(
            ["方案", "胜笔/平仓 · 胜率", "累计收益", "最大收盘回撤"],
            [[v, *row(k)] for k, v in main.items()],
        ),
        YEARS=render(combos("年度", "v3", "v4"), years),
        DATES=render(
            combos("空仓起点", "v4 主估价", "v4 仅直接"),
            [
                pair(v, row(ACTIVE, "matched", k), row(ACTIVE, "direct_only", k))
                for k, v in dates.items()
            ],
        ),
        SCENARIOS=render(
            combos("2020 年起", "v3", "v4"),
            [pair(v, row("v3", k), row(ACTIVE, k)) for k, v in modes.items()],
        ),
    )


def verify(*, write=False):
    old = body = REPORT.read_text(encoding="utf8")
    for key, table in blocks().items():
        start, end = "<!-- " + key + " -->", "<!-- /" + key + " -->"
        if "@@" + key + "@@" in body and write:
            body = body.replace("@@" + key + "@@", start + end)
        if body.count(start) != 1 or body.count(end) != 1:
            raise ValueError("缺少唯一分区 " + key)
        left = body.index(start) + len(start)
        right = body.index(end, left)
        body = body[:left] + "\n" + table + "\n" + body[right:]
    if old != body:
        if not write:
            raise ValueError("报告与冻结数据不一致")
        REPORT.write_text(body, encoding="utf8", newline="\n")
    print("v4 tables OK")


if __name__ == "__main__":
    verify(write=sys.argv[1:] == ["--write"])
