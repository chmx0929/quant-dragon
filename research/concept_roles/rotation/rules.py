"""订单与筛选字典。所有涨跌阈值见 features，逐日计数从交易日历取。"""

from __future__ import annotations

from dataclasses import asdict, dataclass

WAVE = ("混合", "4日", "10日", "20日")
ROLE = (
    "全部",
    "龙头",
    "中军",
    "弹性",
    "小弟",
    "同轮至少两角",
    "龙头兼中军",
    "仅小弟",
    "龙头或中军",
    "未设角色门",
    "同轮单角色",
    "非核心",
)
AGE = (
    (0, 4),
    (5, 20),
    (21, 60),
    (61, 160),
    (0, 120),
    (0, 2),
    (1, 20),
    (0, 40),
    (5, 60),
    (21, 120),
    (61, 250),
    (121, 250),
    (0, 250),
)
ENTRY = (
    "无附加条件",
    "单日回落≥3%",
    "三日回落≥5%",
    "五日回落≥8%",
    "量比≤0.7且收阴",
    "回踩上行20日线",
    "低位收阳",
    "重回MA5",
    "20日收盘突破",
    "120日价格区间下1/3",
    "年高一半以下",
    "年高1/3以下",
    "群组回暖且个股未大涨",
    "放量收强",
    "量比≤0.8",
    "三日回落≥3%",
    "三日回落≥7%",
    "低位缩量",
    "五日回落≥5%",
    "回暖后翻红",
    "20日区间下1/3",
    "深跌缩量",
    "跌后止跌",
    "个股抗跌",
)
RANK = (
    "五日最弱",
    "当日最弱",
    "二十日最强",
    "低波动",
    "大成交额",
    "最缩量",
    "三日跌幅除以波动率",
    "最近一轮涨幅",
    "群组近三日强",
    "低流通市值",
    "二十日最弱",
    "三日最弱",
    "高波动",
    "五日最强",
    "规则随机",
)
MARKET = (
    "不限",
    "上涨占比≤25%",
    "上涨占比≤40%",
    "主板等权在MA20上",
    "主板三日跌≥2%",
    "昨日上涨≤35%且今日修复",
    "上涨占比≤20%",
    "上涨占比≤30%",
    "上涨占比≤35%",
    "上涨占比≤50%",
    "主板等权在MA60上",
    "回避主板五日跌逾7%",
    "主板等权在MA20下",
    "上涨占比≤15%",
    "上涨占比≤45%",
)
DAY = ("每日", "周一", "周二", "周三", "周四", "周五")
# 基点，相对当日官方参考昨收。开盘达到首个放弃价不成交。
GAPS = (950, 300, 100, 0, -100, 200, -200, 500, -50, 50)
EXIT = (
    "固定1日",
    "固定3日",
    "固定5日",
    "固定10日",
    "固定20日",
    "固定60日",
    "固定120日",
    "固定250日",
    "跌破MA5或10日",
    "跌破MA10或20日",
    "盈5亏4或5日",
    "盈8亏5或10日",
    "盈15亏8或30日",
    "收盘回撤5或10日",
    "收盘回撤8或20日",
    "群组涨5或10日",
    "群组涨10或60日",
    "群组涨15或120日",
    "固定2日",
    "固定4日",
    "固定7日",
    "固定15日",
    "收阳获利或5日",
    "等下一轮或40日",
    "盈3亏5或3日",
    "盈10亏7或15日",
    "跌破MA20或40日",
    "只按资格退出",
)
TIMEOUT = (
    1,
    3,
    5,
    10,
    20,
    60,
    120,
    250,
    10,
    20,
    5,
    10,
    30,
    10,
    20,
    10,
    60,
    120,
    2,
    4,
    7,
    15,
    5,
    40,
    3,
    15,
    40,
    9999,
)
AXES = (
    "wave",
    "role",
    "age",
    "entry",
    "rank",
    "market",
    "day",
    "gap",
    "cool",
    "slots",
    "exit",
)
BOOK = AXES[:5]
LABEL = dict(
    zip(
        AXES,
        (
            "行情",
            "角色",
            "距确认交易日",
            "入场",
            "排序",
            "市场",
            "信号日",
            "首个放弃价涨幅",
            "卖后冷却",
            "仓数",
            "退出",
        ),
        strict=True,
    )
)
APPLY = (
    WAVE,
    ROLE,
    [f"{a}–{b}" for a, b in AGE],
    ENTRY,
    RANK,
    MARKET,
    DAY,
    [f"{v / 100:+g}%" for v in GAPS],
    None,
    None,
    EXIT,
)
MAX_PICK = 32
MAX_SLOTS = 20


@dataclass(frozen=True, order=True)
class Rule:
    wave: int
    role: int
    age: int
    entry: int
    rank: int
    market: int
    day: int
    gap: int
    cool: int
    slots: int
    exit: int

    def __post_init__(self):
        for name, vals in zip(AXES, APPLY, strict=True):
            v = getattr(self, name)
            if v < 0 or (vals is not None and v >= len(vals)):
                raise ValueError(f"未定义的参数 {name}={v}")
        if not 1 <= self.slots <= MAX_SLOTS:
            raise ValueError("仓数越界")

    def terms(self):
        return {
            LABEL[k]: vals[v] if vals else int(v)
            for (k, v), vals in zip(asdict(self).items(), APPLY, strict=True)
        }

    @property
    def book(self):
        return tuple(getattr(self, k) for k in BOOK)

    @property
    def order(self):
        return tuple(getattr(self, k) for k in AXES[len(BOOK) :])
