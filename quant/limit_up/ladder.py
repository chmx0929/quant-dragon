# -*- coding: utf-8 -*-
"""板块涨停梯队构建 —— 龙头战法「阵型」层。

核心定义（浩哥给出的口径）
--------------------------
涨停梯队 = 同一板块内所有涨停股，按**连板高度**和**角色**排列出的层次结构：
    最高板(龙头/空间板) → 次高板(前排卡位) → 二板 → 首板 → 中军(可能不涨停)

判定健康度的三条规则
--------------------
1. **梯队完整**：有高度(≥3板) + 有宽度(首板≥3只) + 有承接 → 板块强、持续性好
2. **梯队断层**：龙头下面没有次高板（最高板与次高板差距≥3）→ 情绪弱
3. **龙头独苗**：只有龙头涨停、其他掉队（首板≤1）→ 容易退潮

数据来源
--------
tushare limit_list_d(limit_type='U')  涨停明细，含连板数
tushare kpl_list                      开盘啦题材标签（theme / lu_desc）
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any


def _seal_seconds(first_time: str) -> int:
    """把 tushare 的 first_time 归一化成"距 00:00:00 的秒数"，用于稳定排序。

    实测取值形如 "93451"（09:34:51，前导 0 被省略）或 "140721"（14:07:21）。
    无法解析时返回一个**很大**的值 —— 配合 `-sec` 排序，等价于"缺失视为最弱"。
    """
    s = str(first_time or "").strip().replace(":", "")
    if not s.isdigit():
        return 24 * 3600
    n = len(s)
    if n <= 4:                      # "934" / "0934" → HHMM
        s = s.zfill(4) + "00"
    elif n == 5:                    # "93451" → 09:34:51
        s = "0" + s
    elif n > 6:
        return 24 * 3600
    sec = int(s[:2]) * 3600 + int(s[2:4]) * 60 + int(s[4:6])
    # A 股最早集合竞价成交在 09:15，早于 09:00 的值只可能是 "0" 之类的占位符
    return sec if sec >= 9 * 3600 else 24 * 3600


def _fmt_seal(first_time: str) -> str:
    """把 "93451" 显示成 "09:34:51"（解析不了就原样返回）。"""
    sec = _seal_seconds(first_time)
    if sec >= 24 * 3600:
        return str(first_time or "")
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


@dataclass
class LadderRow:
    """一只涨停股的梯队位置。"""
    ts_code: str
    name: str
    boards: int                     # 连板数
    theme: str = ""                 # 题材标签
    reason: str = ""                # 涨停原因
    amount: float = 0.0             # 成交额（元）
    float_mv: float = 0.0           # 流通市值（元）
    first_time: str = ""            # 首次封板时间
    open_times: int = 0             # 开板次数
    is_zhongjun: bool = False       # 是否认定中军

    def to_dict(self) -> dict:
        """转 dict 并补两个**派生量**：`amount_yi` / `float_mv_yi`（单位亿元，供展示）。

        ★ 原始 `amount` / `float_mv` 仍是元，两者都保留 —— 报告用亿元列，
          计算用元，换算不要在调用方各写一遍。
        """
        d = self.__dict__.copy()
        d["amount_yi"] = round(self.amount / 1e8, 2)
        d["float_mv_yi"] = round(self.float_mv / 1e8, 2)
        return d


@dataclass
class ThemeLadder:
    """一个题材/板块的完整梯队。"""
    theme: str
    rows: list[LadderRow] = field(default_factory=list)

    @property
    def limit_count(self) -> int:
        """该题材当日涨停家数（= 梯队行数）。"""
        return len(self.rows)

    @property
    def max_boards(self) -> int:
        """该题材的最高连板数（空梯队返回 0 —— 「没有」不是「1 板」）。"""
        return max((r.boards for r in self.rows), default=0)

    @property
    def dragon(self) -> LadderRow | None:
        """龙头 = 该题材内连板最高者（高度即旗帜）。

        ★ 修正（2026-09-30）：原先的次键写成 `r.first_time or "99:99"` 且参与 `max`，
          语义是反的 ——（a）tushare 的 first_time 是无冒号的 "93451"/"140721" 变长字符串，
          字典序 ≠ 时间序；（b）缺失值被填成 "99:99"（字典序最大），反而**优先**当上龙头。
          正确口径：连板数最高 → 开板次数最少 → 首次封板时间最早。
        """
        if not self.rows:
            return None
        return max(self.rows, key=lambda r: (r.boards, -r.open_times, -_seal_seconds(r.first_time)))

    @property
    def zhongjun(self) -> list[LadderRow]:
        """该题材里被认定为中军的涨停股（流通市值 + 成交额双门槛）。"""
        return [r for r in self.rows if r.is_zhongjun]

    def tier_map(self) -> dict[int, list[str]]:
        """{连板数: [股票名, ...]}，从高到低。"""
        m: dict[int, list[str]] = defaultdict(list)
        for r in self.rows:
            m[r.boards].append(r.name)
        return dict(sorted(m.items(), key=lambda kv: -kv[0]))

    def health(self) -> dict[str, Any]:
        """板块健康度诊断（对应浩哥给的"梯队完整/断层/独苗"三态）。"""
        tiers = self.tier_map()
        heights = sorted(tiers.keys(), reverse=True)
        top = heights[0] if heights else 0
        second = heights[1] if len(heights) > 1 else 0
        first_boards = len(tiers.get(1, []))
        has_zhongjun = len(self.zhongjun) > 0

        gap = top - second
        if top <= 1:
            state, desc = "无高度", "全是首板，尚无龙头确立"
        elif gap >= 3 or first_boards <= 1:
            state, desc = "龙头独苗", f"{top}板龙头独走，梯队断层（次高{second}板/首板{first_boards}只），易退潮"
        elif gap <= 1 and first_boards >= 3:
            state, desc = "梯队完整", f"有高度({top}板)有宽度(首板{first_boards}只)有承接，持续性好"
        else:
            state, desc = "梯队偏弱", f"{top}板领先但次高仅{second}板、首板{first_boards}只，中间有断层"

        score = 0.0
        score += min(top, 8) * 1.0                    # 高度
        score += min(first_boards, 8) * 0.8           # 宽度
        score += 1.5 if second >= top - 1 and second > 0 else 0   # 承接
        score += 2.0 if has_zhongjun else 0           # 中军
        return {
            "theme": self.theme,
            "limit_count": self.limit_count,
            "max_boards": top,
            "second_boards": second,
            "first_board_count": first_boards,
            "has_zhongjun": has_zhongjun,
            "state": state,
            "desc": desc,
            "score": round(score, 2),
            "tiers": {str(k): v for k, v in tiers.items()},
        }


def build_ladders(limit_rows: list[dict], kpl_rows: list[dict],
                  st_codes: set[str] | None = None) -> list[ThemeLadder]:
    """把涨停明细 + 题材标签，聚合成按题材分组的梯队。"""
    st_codes = st_codes or set()

    # 1) 题材标签映射：ts_code -> (theme, reason)
    theme_of: dict[str, tuple[str, str]] = {}
    for r in kpl_rows:
        code = str(r.get("ts_code") or "")
        th = str(r.get("theme") or "").strip()
        desc = str(r.get("lu_desc") or "").strip()
        if code and th:
            theme_of[code] = (th, desc)

    # 2) 组装行
    by_theme: dict[str, list[LadderRow]] = defaultdict(list)
    for r in limit_rows:
        code = str(r.get("ts_code") or "")
        if not code or code in st_codes:
            continue
        th, reason = theme_of.get(code, (str(r.get("industry") or "未分类"), ""))
        # 题材可能是 "A+B" 形式，取主题材（第一个）
        # ★ 2026-10-13 审计更正（scripts/audit_label_sources.py）：
        #   kpl 的 `theme` **实际用「、」分隔多题材**（实测当日 39/39 只涨停股都是复合名，
        #   如「AI视频、AI应用」）⇒ 上面这行按 `"+"` 切分是**死分支**，等于没切。
        #   现状行为 = **整串作分组键**（29 组），「取第一个题材」实际发生在下游
        #   `engine/theme_pick.py::_ladder_themes` 的 `split("、")[0]`（29 组 → 24 个题材）。
        #   ⚠️ 改这里会改变题材分组 ⇒ 属**路由键 / 策略改动**，须先回测证明正增量
        #   （纪律 17/18：取消冻结期 ≠ 取消取证），故本轮**只留注释、不改行为**。
        main_theme = th.split("+")[0].strip() or "未分类"
        row = LadderRow(
            ts_code=code,
            name=str(r.get("name") or ""),
            boards=int(r.get("limit_times") or 1),
            theme=main_theme,
            reason=reason,
            amount=float(r.get("amount") or 0),
            float_mv=float(r.get("float_mv") or 0),
            first_time=_fmt_seal(str(r.get("first_time") or "")),
            open_times=int(r.get("open_times") or 0),
        )
        by_theme[main_theme].append(row)

    # 3) 中军标记
    #    ★ 修正：中军定义是"不一定要涨停"，因此不能只在涨停名单内找。
    #    这里只做**涨停股中的准中军**标记（说明该题材的资金容量），
    #    真正的中军由 quant.limit_up.zhongjun_scan 从板块全成分股扫描。
    ladders = [ThemeLadder(theme=t, rows=sorted(rs, key=lambda r: (-r.boards, r.name)))
               for t, rs in by_theme.items()]
    ladders.sort(key=lambda l: (-l.limit_count, -l.max_boards))
    return ladders


def _board_rank(label: str) -> int:
    """板数标签 -> 数值。★ 原先按字符串排序，"10板" 会排在 "2板" 前面。"""
    if label == "首板":
        return 1
    try:
        return int(str(label).rstrip("板"))
    except (TypeError, ValueError):
        return 10 ** 6


def market_overview(limit_rows: list[dict], ladders: list[ThemeLadder]) -> dict[str, Any]:
    """全市场涨停总览 —— 情绪温度计。"""
    total = len(limit_rows)
    boards = [int(r.get("limit_times") or 1) for r in limit_rows]
    dist: dict[str, int] = defaultdict(int)
    for b in boards:
        dist["首板" if b == 1 else f"{b}板"] += 1
    top = max(ladders, key=lambda l: l.max_boards, default=None)
    return {
        "total_limit_up": total,
        "board_distribution": dict(sorted(dist.items(),
                                          key=lambda kv: _board_rank(kv[0]))),
        "max_boards": max(boards) if boards else 0,
        "highest_theme": top.theme if top else "",
        "highest_stock": top.dragon.name if top and top.dragon else "",
        "ladder_state": top.health()["state"] if top else "无",
    }
