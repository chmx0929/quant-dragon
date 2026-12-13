"""静态成员的已确认波段展示。纯本地转换，不参与交易回放。"""

from collections import Counter, defaultdict

from engine.v7_universe import eligible, stock_name
from .library_filter import excluded

ROLE_ORDER = ["龙头", "中军", "小弟", "弹性"]
HEADER = [
    "概念/板块",
    "角色",
    "代码",
    "名称",
    "最近已确认行情段",
    "来源",
    "近3期核心次数(自动)",
]

manual = {
    "华为昇腾": [("龙头", "000158.SZ"), ("中军", "600839.SH"), ("小弟", "002261.SZ")],
    "DeepSeek概念": [
        ("龙头", "000818.SZ"),
        ("中军", "600126.SH"),
        ("小弟", "600797.SH"),
    ],
    "AI视频": [("龙头", "603721.SH"), ("中军", "002555.SZ"), ("小弟", "603598.SH")],
    "低空经济": [
        ("龙头", "002085.SZ"),
        ("中军", "001696.SZ"),
        ("弹性", "600843.SH"),
        ("小弟", "000099.SZ"),
    ],
    "机器人概念": [
        ("龙头", "002050.SZ"),
        ("中军", "601689.SH"),
        ("弹性", "603728.SH"),
        ("小弟", "002896.SZ"),
    ],
    "证券": [
        ("龙头", "601162.SH"),
        ("中军", "600030.SH"),
        ("弹性", "000750.SZ"),
        ("小弟", "601099.SH"),
    ],
}


def build_rows(history, master, day, types=None):
    if master["through"] < day:
        raise ValueError("证券资格过期，不能写入")
    groups = defaultdict(list)
    for x in history:
        if (
            x.get("confirmed")
            and x["confirmed"] <= day
            and not excluded(x["theme"], x.get("code", ""), types)
        ):
            groups[(x["theme"], x["code"])].append(x)
    names = Counter(n for n, _ in groups)
    out = []
    for (theme, index), waves in sorted(
        groups.items(), key=lambda item: (item[0][0] not in manual, item[0])
    ):
        recent = sorted(waves, key=lambda x: x["confirmed"])[-3:]
        label = theme if names[theme] == 1 else f"{theme} ({index})"
        count = Counter(
            code for ep in recent for code in {c["code"] for c in ep["cores"]}
        )
        choices = {}
        for wave in reversed(recent):
            for core in wave["cores"]:
                role = "小弟" if core["role"] == "前排" else core["role"]
                if role in ROLE_ORDER:
                    choices.setdefault((role, core["code"]), wave)
        # 人工仅做注记，不能挤掉自动角色，也不把最近行情的日期套到未参与的代码上。
        annotations = set(manual.get(theme, ()))
        for pair in annotations:
            choices.setdefault(pair, None)
        for role, code in sorted(choices, key=lambda k: (ROLE_ORDER.index(k[0]), k[1])):
            if not eligible(master, code, day):
                continue
            wave = choices[role, code]
            tag = "历史自动" if wave else "视频/人工对齐"
            if wave and (role, code) in annotations:
                tag += "及人工对齐"
            interval = f"{wave['start']}~{wave['peak']}" if wave else "仅人工"
            out.append(
                [
                    label,
                    role,
                    code,
                    stock_name(master, code, day),
                    interval,
                    tag,
                    count[code],
                ]
            )
    return out
