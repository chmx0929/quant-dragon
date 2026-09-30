# -*- coding: utf-8 -*-
"""题材上下文 —— 一条题材当日的「全量事实」，供选股 / 低吸 / 中军三条路径共用。

背景
----
quant/screen/candidate.py（强势股）、scripts/low_absorb.py（低吸）、
quant/limit_up/zhongjun_scan.py（中军）此前各自独立地把同一套调用跑一遍：
ths_index → ths_member → daily → daily_basic → limit_list_d → stock_st → stock_basic。
在 engine/theme_pick.py 里，一个题材至少要跑两遍。

本模块把它收敛成「一次构建、多处复用」，并且**严格保持原有口径**：

    候选池 m = 题材成分股 ∩ 主板前缀 ∩ 非 ST，已左连接 circ_mv / turnover_rate

★ 顺带修掉一处口径不一致：zhongjun_scan 此前**没有**剔除 ST，与 README 的
  「主板非 ST」硬约束不符；现在统一由本模块过滤。
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import MAIN_BOARD_PREFIX  # noqa: E402
from quant.limit_up.ths_index import find_ths_index, members_of  # noqa: E402


@dataclass
class ThemeContext:
    theme: str
    date: str
    error: str = ""                      # "" | "no_index" | "no_members"
    ths_code: str = ""
    ths_name: str = ""
    members: set[str] = field(default_factory=set)
    m: Any = None                        # DataFrame：成分股 ∩ 主板 ∩ 非 ST
    limit_map: dict[str, dict] = field(default_factory=dict)
    st_codes: set[str] = field(default_factory=set)
    nmeta: dict[str, tuple[str, str]] = field(default_factory=dict)

    @property
    def limit_codes(self) -> set[str]:
        return set(self.limit_map)

    @property
    def names(self) -> dict[str, str]:
        return {c: v[0] for c, v in self.nmeta.items()}

    def name_of(self, code: str) -> str:
        return self.nmeta.get(code, (code, ""))[0]

    def industry_of(self, code: str) -> str:
        return self.nmeta.get(code, (code, ""))[1]


_CTX: dict[tuple[str, str, str], ThemeContext] = {}


def build(pro, theme: str, date: str, ths_code: str | None = None) -> ThemeContext:
    """构建（或取进程内缓存的）题材上下文。"""
    key = (str(theme), str(date), str(ths_code or ""))
    if key not in _CTX:
        _CTX[key] = _build(pro, theme, date, ths_code)
    return _CTX[key]


def _build(pro, theme: str, date: str, ths_code: str | None) -> ThemeContext:
    ctx = ThemeContext(theme=theme, date=date)

    if ths_code:
        ctx.ths_code, ctx.ths_name = str(ths_code), theme
    else:
        idx = find_ths_index(pro, theme)
        if not idx:
            ctx.error = "no_index"
            return ctx
        ctx.ths_code, ctx.ths_name, _ = idx[0]

    ctx.members = set(members_of(pro, ctx.ths_code))
    if not ctx.members:
        ctx.error = "no_members"
        return ctx

    try:
        nb = pro.stock_basic(exchange="", list_status="L",
                             fields="ts_code,name,industry")
        ctx.nmeta = {str(r["ts_code"]): (str(r["name"]), str(r["industry"]))
                     for _, r in nb.iterrows()}
    except Exception:  # noqa: BLE001
        ctx.nmeta = {}

    try:
        daily = pro.daily(trade_date=date)
        basic = pro.daily_basic(trade_date=date)
    except Exception as e:  # noqa: BLE001
        print(f"[theme_ctx] {theme} {date} 日线失败: {str(e)[:80]}", file=sys.stderr)
        ctx.m = daily.iloc[0:0] if daily is not None else None
        return ctx

    try:
        lim = pro.limit_list_d(trade_date=date, limit_type="U")
    except Exception:  # noqa: BLE001
        lim = None
    if lim is not None and len(lim):
        for rec in lim.to_dict("records"):
            code = str(rec.get("ts_code") or "")
            if not code:
                continue
            try:
                lt = float(rec.get("limit_times"))
                lt = int(lt) if lt == lt else 1        # NaN -> 1
            except (TypeError, ValueError):
                lt = 1
            rec["limit_times"] = lt
            ctx.limit_map[code] = rec

    try:
        sdf = pro.stock_st(trade_date=date)
        ctx.st_codes = {str(c) for c in sdf["ts_code"]} if len(sdf) else set()
    except Exception:  # noqa: BLE001
        ctx.st_codes = set()

    if basic is not None and "ts_code" in getattr(basic, "columns", []):
        m = daily.merge(basic[["ts_code", "circ_mv", "turnover_rate"]],
                        on="ts_code", how="left")
    else:
        m = daily
    m = m[m["ts_code"].isin(ctx.members)]
    m = m[m["ts_code"].str.split(".").str[0].str.startswith(MAIN_BOARD_PREFIX)]
    m = m[~m["ts_code"].isin(ctx.st_codes)]
    ctx.m = m.reset_index(drop=True)
    return ctx


def clear_cache() -> None:
    """清空进程内上下文缓存（测试用）。"""
    _CTX.clear()
