# -*- coding: utf-8 -*-
"""选股域（domain）定义与判定 —— 研究脚本共用，保证与线上同源。

★ 2026-11-04：此前研究用"近似域"（只加成交额/流通盘/涨幅/非涨停），实测其中**主板仅占 68%**
  —— 32% 是创业板(300/301)/科创板(688/689)，策略根本不会买。在错域上测出的效应量不可直接采信。
  本模块统一提供**真实域**三要素：

  ① 板块：`config.settings.MAIN_BOARD_PREFIX`（600/601/603/605/000/001/002/003）
  ② 非 ST：Tushare `stock_st(trade_date)`，**按月采样 + 就近取值**（ST 状态变化慢，
     逐日拉 669 次会打满限频；月度精度对域过滤足够）
  ③ 题材成分：`PF.load_themes_cached`（**静态快照，无 PIT** —— 这是全项目已知局限，
     与回测 universe 同源，不额外引入新偏差）

用法
    dom = Domain.load()                 # 一次性加载（含 ST 月度缓存）
    dom.in_domain(code, date)           # True/False
"""
from __future__ import annotations

import pickle
from pathlib import Path

from config.settings import MAIN_BOARD_PREFIX

ROOT = Path(__file__).resolve().parent.parent.parent
ST_CACHE = ROOT / "data" / "backtest" / "cache" / "st_monthly.pkl"


def _month_keys(days: list[str]) -> list[str]:
    """从交易日列表取每月最后一个交易日（用于 ST 采样）。"""
    out, seen = [], set()
    for d in days:
        m = str(d)[:6]
        if m not in seen:
            seen.add(m)
            out.append(str(d))
        else:
            out[-1] = str(d)
    return out


class Domain:
    def __init__(self, st: dict[str, set], members: set[str]):
        self.st = st              # {date: set(st codes)}，按月采样
        self.members = members    # 题材成分（静态快照）
        self._st_dates = sorted(st)

    @classmethod
    def load(cls, days: list[str] | None = None, refresh_st: bool = False) -> "Domain":
        st: dict[str, set] = {}
        if ST_CACHE.exists() and not refresh_st:
            try:
                st = pickle.loads(ST_CACHE.read_bytes())
            except Exception:  # noqa: BLE001
                st = {}
        if not st:
            import sys
            sys.path.insert(0, str(ROOT))
            from scripts import backtest_plan_portfolio as B
            pro = B.TX._pro()
            if days is None:
                # ★ 2026-11-14：end 原写死 20261231，2027 年起日历窗口耗尽 ⇒ ST 采样
                #   不再增长且缓存命中后不再重取（静默 fail-open）。改为运行时日期。
                from datetime import datetime as _dt_cls
                cal = pro.trade_cal(exchange="SSE", start_date="20240101",
                                    end_date=_dt_cls.now().strftime("%Y%m%d"))
                days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
            for d in _month_keys(days):
                try:
                    sdf = pro.stock_st(trade_date=d)
                    st[d] = {str(c) for c in sdf["ts_code"]} if len(sdf) else set()
                except Exception:  # noqa: BLE001
                    st[d] = set()
            try:
                ST_CACHE.parent.mkdir(parents=True, exist_ok=True)
                ST_CACHE.write_bytes(pickle.dumps(st))
            except OSError as _e:
                # 缓存写不进不应影响扫描（下次重拉），但必须留痕，不能静默
                import sys as _sys
                print(f"[domain] ⚠ ST 缓存写入失败（{type(_e).__name__}）：本次照常运行，"
                      f"下次将重新拉取", file=_sys.stderr)

        members: set[str] = set()
        try:
            import sys
            sys.path.insert(0, str(ROOT))
            from scripts import backtest_plan_portfolio as B
            th = B.PF.load_themes_cached(B.TX._pro(), 40)
            for codes in th.values():
                members |= {str(c) for c in codes}
        except Exception:  # noqa: BLE001
            members = set()
        return cls(st, members)

    def st_on(self, date: str) -> set:
        """取不晚于 date 的最近一次 ST 采样（带 memo，扫描时按日复用）。"""
        _memo = getattr(self, "_memo", None)
        if _memo is None:
            _memo = self._memo = {}
        if date in _memo:
            return _memo[date]
        if not self._st_dates:
            return set()
        lo, hi, ans = 0, len(self._st_dates) - 1, None
        while lo <= hi:
            mid = (lo + hi) // 2
            if self._st_dates[mid] <= str(date):
                ans = self._st_dates[mid]
                lo = mid + 1
            else:
                hi = mid - 1
        v = self.st.get(ans, set()) if ans else set()
        _memo[date] = v
        return v

    def in_domain(self, code: str, date: str) -> bool:
        if code.split(".")[0][:3] not in MAIN_BOARD_PREFIX:
            return False
        if self.members and code not in self.members:
            return False
        return code not in self.st_on(date)
