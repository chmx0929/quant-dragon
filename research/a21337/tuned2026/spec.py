"""历史研究对照的冻结参数。不可生成新计划。"""

from dataclasses import dataclass, asdict
import hashlib
import json

RULE_PROFILE = "a21337_tuned2026"
ALGO = "A21337"
STATUS = "active"
EFFECTIVE = "20261217"
PREVIOUS_DAY = "20261216"
VERSION = "tuned2026"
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
SEEDS = {
    "risk": "c7aede5c0e8dd3f2849fde4b376542b5a862f854631081d8def8c51fc79e0653",
    "labels": "8831f67d5a0555cdf8ab40ce1f8d1d8666d80ede0fce44acf379d17ec3ef03be",
}
# 仅对 20261216 已发布的 v1 空仓计划开放一次按日期读取的交接。
HANDOFF_SHA = "55f03e05ed1bec4f3cec0905820c08f6b9040355dfd1742973db971e9f74fc3f"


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
    risk=[LISTED_MIN_DAYS, UNLOCK_DAYS, SEEDS["risk"]],
)
FINGERPRINT = hashlib.sha256(json.dumps(PARAMETERS, sort_keys=True).encode()).hexdigest()[:16]
