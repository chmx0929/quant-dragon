"""A21337 限价版。单仓上限为模型净值的一半，次晨按当日参考价换算委托。"""

from dataclasses import dataclass, asdict
import hashlib
import json

RULE_PROFILE = "a21337_limit_v3"
ALGO = "A21337"
STATUS = "active"
EFFECTIVE = "20261217"
PREVIOUS_DAY = "20261216"
VERSION = "limit_v3"
CONCEPTS = 323
LISTED_MIN_DAYS = 60
UNLOCK_DAYS = 30
# 40 日窗口前预留 55 个交易日，长停牌时仍要从最后真实成交价计算复牌收益。
HISTORY_DAYS = 96
# 均线乖离以百分点计。贴线误差不能随预热长度改变 50% 分支。
MA_ZERO_TOL = 1e-10
BREADTH_SPLIT = 0.50
SENTIMENT_MIN = 70
LIMIT_UP_MIN = 80
AMOUNT_RATIO = 1.10
ADVANCE_MIN = 0.50
SINGLE_POSITION = True
# 只在收盘已空仓时生成订单。未成交余额、竞价价格改善留在现金，不递补。
BUDGET_BP = 5000
OFFER = (0, 0, 0, 0)
MORNING_STOP = "092300"
CAPITAL_SHA = "4dc2e6207754a7cb8d46a9a403e433789188fb7b7fa8e2ddc0c1b1e1f9629984"


def exit_terms(leg):
    """购买计划一经确定，持有天数和收盘回撤条件随仓位保留。"""
    return [leg.hold, leg.trail, 0, 0]


SEEDS = {
    "prior": "5a6b9bd20db4cf34eb3747b2e4a57aaed87b58940b5d62155697c848545dbcf7",
    "risk": "c7aede5c0e8dd3f2849fde4b376542b5a862f854631081d8def8c51fc79e0653",
    "labels": "8831f67d5a0555cdf8ab40ce1f8d1d8666d80ede0fce44acf379d17ec3ef03be",
}
# 仅对 20261216 已发布的 v1 空仓计划开放一次按日期读取的交接。
HANDOFF_SHA = "55f03e05ed1bec4f3cec0905820c08f6b9040355dfd1742973db971e9f74fc3f"

# 次日收盘需要的历史行情索引，在交接当晚之后留存。旧计划的决策依据仍只认原件。
HANDOFF_INPUT_SHA = "185c76b9c9542c223ef61683b517e4e9f5b581011ed086b5709b10e933954637"


@dataclass(frozen=True)
class Branch:
    name: str
    buy: int
    market: int
    cap: int
    sell: int
    hold: int
    trail: int
    min_gain: float
    min_location: float
    min_amount: float
    max_prev: float


LEADER = Branch("高相关领涨", 2903, 33, 0, 136, 6, 0, 3.0, 0.65, 0.7, 12.0)
BREAKOUT = Branch("平台突破", 1277, 11, 0, 226, 4, 3, 3.5, 0.65, 2.0, 10.0)
BRANCHES = {leg.buy: leg for leg in (LEADER, BREAKOUT)}
PARAMETERS = dict(
    version=RULE_PROFILE,
    capital=[BUDGET_BP, CAPITAL_SHA],
    clock=["preopen", MORNING_STOP, "session"],
    account="flat-only-reserve-at-bid",
    entry="strictly-below-reference-through-only",
    settlement="verified-auction-or-worst-in-range",
    sell=["floor-strict-through-tplus1", *OFFER],
    effective=EFFECTIVE,
    split=BREADTH_SPLIT,
    market=[SENTIMENT_MIN, LIMIT_UP_MIN, AMOUNT_RATIO, ADVANCE_MIN, MA_ZERO_TOL],
    branches=[asdict(v) for v in BRANCHES.values()],
    graph=dict(
        history=HISTORY_DAYS,
        window=40,
        paired=32,
        recent=20,
        paired_recent=16,
        neighbors=12,
        minimum=0.30,
        triangle=0.35,
    ),
    risk=[
        LISTED_MIN_DAYS,
        UNLOCK_DAYS,
        SEEDS["risk"],
        SEEDS["prior"],
        "verified-notices-v3",
        "issuer-union",
        "two-pass-float-pages",
    ],
    quote_policy="historical-anchor-official-bands-only",
)
FINGERPRINT = hashlib.sha256(json.dumps(PARAMETERS, sort_keys=True).encode()).hexdigest()[:16]
