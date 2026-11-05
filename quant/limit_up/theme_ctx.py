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

#: **降级计数器**（2026-10-13）：口径降级必须留痕、可被事后归因（纪律 35③）。
_FALLBACKS: dict[str, int] = {}


@dataclass
class ThemeContext:
    """一个题材在某交易日的上下文快照（三条选股路径共用的唯一入口）。

    内容 = 成分股 ∩ 主板 ∩ 非 ST（`m`）+ 当日行情 + 涨停映射（`limit_map`）+ 名称/行业表。
    ★ `error` 是**机器码**（`""` / `no_index` / `no_members`），`error_detail` 才是人话原因；
      既有判据只认机器码，新增说明不得塞进 `error`（那会让下游 filter 失效）。
    """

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
    #: 错误**原因**（2026-10-13 新增）：把「题材作废」从静默变为可解释。
    #  `error` 保持机器码不变（"no_index" 等），原因单独放这里，避免破坏既有判据。
    error_detail: str = ""

    @property
    def limit_codes(self) -> set[str]:
        """当日该题材内**涨停**的代码集合（`limit_map` 的键）。"""
        return set(self.limit_map)

    @property
    def names(self) -> dict[str, str]:
        """代码 → 名称（从 `nmeta` 投影；只读用途）。"""
        return {c: v[0] for c, v in self.nmeta.items()}

    def name_of(self, code: str) -> str:
        """代码 → 名称；查不到时**回落成代码本身**（不返回空串，避免报告出现空名）。"""
        return self.nmeta.get(code, (code, ""))[0]

    def industry_of(self, code: str) -> str:
        """代码 → 行业；查不到返回空串（行业缺失是常态，不该报错）。"""
        return self.nmeta.get(code, (code, ""))[1]


_CTX: dict[tuple[str, str, str], ThemeContext] = {}


def build(pro, theme: str, date: str, ths_code: str | None = None) -> ThemeContext:
    """构建（或取进程内缓存的）题材上下文。"""
    key = (str(theme), str(date), str(ths_code or ""))
    if key not in _CTX:
        _CTX[key] = _build(pro, theme, date, ths_code)
    return _CTX[key]


def _build(pro, theme: str, date: str, ths_code: str | None) -> ThemeContext:
    """真正构建上下文：解析唯一可用指数 → 取成分 → 并当日行情与涨停映射。

    失败（无指数 / 无成分）走 `error` + `error_detail` 双字段，**不抛异常** ——
    单个题材作废不该中断整轮选股，但必须留下可解释的原因。
    """
    ctx = ThemeContext(theme=theme, date=date)

    if ths_code:
        ctx.ths_code, ctx.ths_name = str(ths_code), theme
    else:
        # ★ 2026-10-13：传 date ⇒ A 股过滤 + 新鲜度闸门（原先不过滤交易所，
        #   会把港股/美股指数当 A 股板块用）
        idx = find_ths_index(pro, theme, date)
        if not idx:
            ctx.error = "no_index"
            # 原因单独记录（纪律 35③：兜底不得只 pass —— 降级要留痕）
            try:
                from quant.ths_concept.resolve import resolve_theme
                ctx.error_detail = resolve_theme(pro, theme, date).reason
            except Exception as e:  # noqa: BLE001
                _FALLBACKS["ctx_resolve_reason"] = \
                    _FALLBACKS.get("ctx_resolve_reason", 0) + 1
                print(f"[theme_ctx] ⚠ 解析失败原因获取失败"
                      f"（{type(e).__name__}: {e}）", file=sys.stderr)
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
