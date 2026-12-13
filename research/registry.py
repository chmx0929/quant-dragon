"""研究目录。状态描述候选资格，不能用于启停外部任务。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Direction:
    key: str
    title: str
    status: str
    guide: str
    purpose: str
    # 保留看板历史分组键及收藏链接。一个研究方向可以有多类证据。
    groups: tuple[str, ...] = ()


DIRECTIONS = (
    Direction(
        "concept_roles",
        "概念角色",
        "继续验证",
        "research/concept_roles/README.md",
        "复核历史同涨群的多重角色、独立选股和盘中主题的成分时点与成交。",
        ("core", "theme"),
    ),
    Direction(
        "p01",
        "P01 改进",
        "继续验证",
        "research/p01/README.md",
        "对照涨幅限制、同群强弱、买卖联动与分仓，不改变线上参数。",
    ),
    Direction(
        "huimaqiang",
        "尾盘回马枪 H01",
        "停止选参",
        "research/huimaqiang/README.md",
        "修正成交后未通过。保留纸面扫描和历史复现。",
        ("hmq",),
    ),
    Direction(
        "blogger",
        "博主推荐",
        "仅追踪",
        "research/blogger/README.md",
        "保留带时间戳的记录和台账，旧规则退出候选。",
        ("blog",),
    ),
    Direction(
        "discovery",
        "Codex 自主策略",
        "已结项",
        "research/discovery/README.md",
        "D01、D02 未通过复核。仅保留冻结对照与复现。",
        ("discovery",),
    ),
)


def ongoing():
    return tuple(d for d in DIRECTIONS if d.status == "继续验证")
