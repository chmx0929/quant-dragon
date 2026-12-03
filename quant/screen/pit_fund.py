# -*- coding: utf-8 -*-
"""PIT 财务快照：给「大佬经验」评分卡补上真正的财报质量维度（2026-11-16）。

为什么需要它
------------
上一版段永平/巴菲特/林奇只能用价格代理（低波动、回撤浅），因为它们最核心的是
ROE、负债率、经营现金流、净利增速、PEG —— 而回测必须用 **PIT**（point-in-time）数据：
只能用「公告日 <= 信号日」的记录。用报告期（end_date）对齐是典型前视偏差：
2025 年报可能 2026-04 才公告，在 2025-12 就用它是偷看未来。

数据源
------
- data/backtest/cache/fina_ext_panel.pkl：{code: [[ann_date, 40 个指标...], ...]}
  （2026-11-07 抓取，报告期 20230331~20260930，6672 只票）
- data/backtest/cache/pe_panel.pkl：{dates, codes, mat} 的 PE(TTM) 稠密矩阵（1172 日 × 5525 只）

对外只暴露两个东西：PitFund.load() 与 PitFund.snapshot(date)，snapshot 返回
{code: {roe, debt, growth, ocfps, np_margin, pe}}，取的是「date 当天已经公告的最新一期」。
"""
from __future__ import annotations

import bisect
import pickle
from pathlib import Path

from quant.screen.masters import percentile_map

ROOT = Path(__file__).resolve().parent.parent.parent
CACHE = ROOT / "data" / "backtest" / "cache"
PANEL = CACHE / "fina_ext_panel.pkl"
PE_PANEL = CACHE / "pe_panel.pkl"

#: 评分卡要用的 6 个字段（对应 fin_cols 的列名）
FIELDS = ("roe", "debt_to_assets", "netprofit_yoy", "ocfps", "netprofit_margin")


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


class PitFund:
    """按公告日索引的财务快照。构造一次，反复 snapshot 不同日期。"""

    def __init__(self, panel_path=None, pe_path=None):
        raw = pickle.loads(Path(panel_path or PANEL).read_bytes())
        cols = list(raw.get("fin_cols") or [])
        self.idx = {c: i for i, c in enumerate(cols)}
        self.by_code = {}
        for code, rows in (raw.get("rows") or {}).items():
            recs = [(str(r[0]), r[1:]) for r in rows if r and str(r[0]).isdigit()]
            recs.sort(key=lambda x: x[0])          # 只按日期排；值里可能有 None，不能整体比较
            if recs:
                self.by_code[code] = ([d for d, _ in recs], [v for _, v in recs])
        self.pe_dates, self.pe_index, self.pe_mat = [], {}, None
        try:
            pe = pickle.loads(Path(pe_path or PE_PANEL).read_bytes())
            self.pe_dates = [str(x) for x in pe["dates"]]
            self.pe_index = {c: i for i, c in enumerate(pe["codes"])}
            self.pe_mat = pe["mat"]
        except (OSError, KeyError, ValueError, pickle.UnpicklingError):
            self.pe_dates = []

    def __len__(self):
        return len(self.by_code)

    def _pick(self, code, date):
        """该 code 在 date 及之前**已公告**的最新一期。"""
        got = self.by_code.get(code)
        if not got:
            return None
        dates, vals = got
        i = bisect.bisect_right(dates, date) - 1
        return vals[i] if i >= 0 else None

    def _pe_row(self, date):
        if not self.pe_dates:
            return -1
        i = bisect.bisect_right(self.pe_dates, date) - 1
        return i if i >= 0 else -1

    def _val(self, row, name):
        j = self.idx.get(name)
        if row is None or j is None or j >= len(row):
            return None
        return _num(row[j])

    def snapshot(self, date):
        """{code: {roe, debt, growth, ocfps, np_margin, pe}}（PIT）。"""
        date = str(date)
        out = {}
        pi = self._pe_row(date)
        for code in self.by_code:
            row = self._pick(code, date)
            if row is None:
                continue
            pe = None
            if pi >= 0:
                ci = self.pe_index.get(code)
                if ci is not None:
                    try:
                        pe = _num(self.pe_mat[pi, ci])
                    except (IndexError, TypeError):
                        pe = None
            out[code] = {
                "roe": self._val(row, "roe"),
                "debt": self._val(row, "debt_to_assets"),
                "growth": self._val(row, "netprofit_yoy"),
                "ocfps": self._val(row, "ocfps"),
                "np_margin": self._val(row, "netprofit_margin"),
                "pe": pe,
            }
        return out

    def snapshot_with_pct(self, date):
        """snapshot + 当日在全市场的 ROE 分位（roe_pct）。

        ★ 为什么用分位而不是绝对阈值：fina_indicator 的 ROE 是**报告期累计值**，
          一季报和年报不可比（一季报 3% 可能等于年化 12%）。而全市场同一天的报告期
          分布相近，用「当日横截面分位」比绝对值稳，也天然 PIT。
        """
        snap = self.snapshot(date)
        roes = {c: v["roe"] for c, v in snap.items() if v.get("roe") is not None}
        pm = percentile_map(roes)
        for code, v in snap.items():
            v["roe_pct"] = pm.get(code)
        return snap

    def snapshot_one(self, code, date):
        """单只票的快照（导出脚本逐票用，避免整市场 dict 开销）。"""
        date = str(date)
        row = self._pick(code, date)
        if row is None:
            return None
        pi = self._pe_row(date)
        pe = None
        if pi >= 0:
            ci = self.pe_index.get(code)
            if ci is not None:
                try:
                    pe = _num(self.pe_mat[pi, ci])
                except (IndexError, TypeError):
                    pe = None
        return {"roe": self._val(row, "roe"), "debt": self._val(row, "debt_to_assets"),
                "growth": self._val(row, "netprofit_yoy"), "ocfps": self._val(row, "ocfps"),
                "np_margin": self._val(row, "netprofit_margin"), "pe": pe}