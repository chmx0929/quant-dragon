# -*- coding: utf-8 -*-
"""候选因子数据面板：技术指标、财务质量、分析师预期、筹码、两融、业绩预告。

为什么单独一层
--------------
这些数据早在 2026-10/11 就下载过，但一直没进因子库：技术因子只有一份 936MB 的
矩阵、财务质量只用于「四条件闸门」、分析师预期只做过报告。因子库要扩充，
第一步不是再拉数据，而是**把已有数据按 PIT 口径接进来**。

统一约定
--------
- 每个查询都是「给定 code + 交易日 day → 标量」，缺失返回 NaN（不填 0）；
- 财务按 **ann_date ≤ day** 取最近一期，不看报告期；
- 分析师/筹码/两融/预告按**当日快照**取，数据终点之后的日期自然为 NaN；
- 所有面板缺文件时**不阻断**：该组因子整列 NaN，覆盖度会在体检里暴露出来。

数据终点（2026-11-12 实测）
--------------------------
    stk_factor_panel  20220104–20261106
    fina_ext_panel    按 ann_date，覆盖至最近公告
    rc_factors        2022–2026
    alt_chips         20240102–20261009
    margin            20240102–20261106
    events            20240102–20261027
"""
from __future__ import annotations

import bisect
import math
import pickle
import sys
from pathlib import Path

NAN = float("nan")

# 技术指标只取与现有量价因子相关性较低的一组（MACD/BOLL 等与均线/动量高度共线）
TECH_COLS = (
    "dmi_adx_bfq", "dmi_pdi_bfq", "dmi_mdi_bfq",
    "cci_bfq", "mfi_bfq", "bias1_bfq",
    "kdj_k_bfq", "kdj_d_bfq", "wr_bfq",
)
FINA_COLS = (
    "grossprofit_margin", "netprofit_margin", "debt_to_assets",
    "roe_yoy", "netprofit_yoy", "or_yoy", "ocfps", "eps",
)
ANALYST_COLS = ("rc_cov_30", "rc_org_30", "rc_eps_rev_90", "rc_buy_30")

#: 候选因子 → 说明（顺序即 FEATURES_CANDIDATES 顺序）
CANDIDATE_NAMES = (
    "adx14", "dmi_dir", "cci14", "mfi14", "bias6", "kdj_j", "wr14",
    "gross_margin", "net_margin", "debt_ratio",
    "roe_yoy", "profit_yoy", "revenue_yoy", "ocf_to_eps",
    "rc_cov_30", "rc_org_30", "rc_eps_rev_90", "rc_buy_30",
    "chip_cost15", "chip_cost85",
    "margin_chg_5d", "margin_chg_20d",
    "forecast_pct",
    "bp", "sp", "div_yield", "ln_total_mv",
)


def _load(path: Path):
    if not path.exists():
        print(f"[alt] 缺面板：{path.name}（该组因子整列 NaN）", file=sys.stderr)
        return None
    try:
        return pickle.loads(path.read_bytes())
    except (OSError, EOFError, pickle.UnpicklingError, ValueError) as e:
        print(f"[alt] 面板损坏：{path.name}（{type(e).__name__}）", file=sys.stderr)
        return None


def load_panels(root: Path) -> dict:
    """加载全部候选面板。返回可直接按 (code, day) 查询的索引结构。"""
    cache = root / "data" / "backtest" / "cache"
    alt = root / "data" / "alt"
    out: dict = {}

    # ── 技术指标矩阵 ────────────────────────────────────────────────
    d = _load(cache / "stk_factor_panel.pkl")
    if d:
        idx = {c: i for i, c in enumerate(d["cols"])}
        use = [c for c in TECH_COLS if c in idx]
        mat = d["mat"][:, :, [idx[c] for c in use]]
        out["tech"] = {
            "dates": [str(x) for x in d["dates"]],
            "codes": [str(x) for x in d["codes"]],
            "cols": use,
            "col_idx": {c: i for i, c in enumerate(use)},
            "date_idx": {str(x): i for i, x in enumerate(d["dates"])},
            "code_idx": {str(x): i for i, x in enumerate(d["codes"])},
            "mat": mat,
        }
        del d
        print(f"[alt] 技术指标 {mat.shape[0]} 日 × {mat.shape[1]} 票 × {mat.shape[2]} 列",
              file=sys.stderr)

    # ── 财务质量（按公告日 PIT）────────────────────────────────────
    d = _load(cache / "fina_ext_panel.pkl")
    if d:
        cols = list(d["cols"])
        idx = {c: i for i, c in enumerate(cols)}
        use = [c for c in FINA_COLS if c in idx]
        rows = {}
        for code, recs in d["rows"].items():
            by_date: dict[str, list] = {}
            for r in recs:
                if not r:
                    continue
                day = str(r[0])
                by_date[day] = [r[1 + idx[c]] for c in use]
            days = sorted(by_date)
            rows[str(code)] = (days, [by_date[x] for x in days])
        out["fina"] = {"cols": use, "col_idx": {c: i for i, c in enumerate(use)},
                       "rows": rows}
        print(f"[alt] 财务质量 {len(rows)} 票 × {len(use)} 列", file=sys.stderr)

    # ── 分析师预期（稀疏快照 → 按日向前填充）──────────────────────
    d = _load(cache / "rc_factors.pkl")
    if d:
        rows = {}
        for code, rec in d.items():
            days = sorted(str(x) for x in rec)
            series = {f: [] for f in ANALYST_COLS}
            last = {f: NAN for f in ANALYST_COLS}
            for day in days:
                v = rec.get(day) or {}
                for f in ANALYST_COLS:
                    x = _num(v.get(f))
                    if math.isfinite(x):
                        last[f] = x
                    series[f].append(last[f])
            rows[str(code)] = (days, series)
        out["analyst"] = {"rows": rows, "cols": ANALYST_COLS}
        print(f"[alt] 分析师预期 {len(rows)} 票（按日向前填充）", file=sys.stderr)

    # ── 筹码（cost15/cost85 偏离）──────────────────────────────────
    d = _load(cache / "alt_chips_20240102_20261009.pkl")
    if d:
        out["chips"] = d.get("rows") or {}
        print(f"[alt] 筹码 {len(out['chips'])} 日", file=sys.stderr)

    # ── 两融余额 ──────────────────────────────────────────────────
    d = _load(root / "data" / "margin" / "margin.pkl")
    if d:
        days = sorted(str(x) for x in d)
        out["margin"] = {
            "data": {str(k): v for k, v in d.items()},
            "dates": days,
            "pos": {x: i for i, x in enumerate(days)},
        }
        print(f"[alt] 两融 {len(days)} 日", file=sys.stderr)

    # ── 估值/规模（daily_basic）────────────────────────────────────
    files = sorted(cache.glob("basic_panel_*.pkl"))
    d = _load(files[-1]) if files else None
    if d:
        out["basic"] = {
            "dates": [str(x) for x in d["dates"]],
            "codes": [str(x) for x in d["codes"]],
            "cols": d["cols"],
            "col_idx": {c: i for i, c in enumerate(d["cols"])},
            "date_idx": {str(x): i for i, x in enumerate(d["dates"])},
            "code_idx": {str(x): i for i, x in enumerate(d["codes"])},
            "mat": d["mat"],
        }
        print(f"[alt] 估值 {d['mat'].shape[0]} 日 × {d['mat'].shape[1]} 票"
              f"（{files[-1].name}）", file=sys.stderr)

    # ── 业绩预告 ──────────────────────────────────────────────────
    files = sorted(alt.glob("events_*.pkl"))
    d = _load(files[-1]) if files else None
    if d:
        out["events"] = {str(k): v for k, v in d.items()}
        print(f"[alt] 业绩预告 {len(d)} 日（{files[-1].name}）", file=sys.stderr)

    return out


def _num(v) -> float:
    try:
        x = float(v)
        return x if math.isfinite(x) else NAN
    except (TypeError, ValueError):
        return NAN


def _tech(alt: dict, name: str, code: str, day: str) -> float:
    t = alt.get("tech")
    if not t:
        return NAN
    di, ci = t["date_idx"].get(day), t["code_idx"].get(code)
    if di is None or ci is None:
        return NAN
    return _num(t["mat"][di, ci, t["col_idx"][name]])


def _fina(alt: dict, code: str, day: str, name: str) -> float:
    f = alt.get("fina")
    if not f:
        return NAN
    rec = f["rows"].get(code)
    if not rec:
        return NAN
    days, vals = rec
    j = bisect.bisect_right(days, day) - 1
    if j < 0:
        return NAN
    return _num(vals[j][f["col_idx"][name]])


def _analyst(alt: dict, code: str, day: str, name: str) -> float:
    a = alt.get("analyst")
    if not a:
        return NAN
    rec = a["rows"].get(code)
    if not rec:
        return NAN
    days, series = rec
    j = bisect.bisect_right(days, day) - 1
    if j < 0:
        return NAN
    return series[name][j]


def _basic(alt: dict, name: str, code: str, day: str) -> float:
    b = alt.get("basic")
    if not b:
        return NAN
    di, ci = b["date_idx"].get(day), b["code_idx"].get(code)
    if di is None or ci is None:
        return NAN
    return _num(b["mat"][di, ci, b["col_idx"][name]])


def _margin(alt: dict, code: str, day: str, back: int) -> float:
    m = alt.get("margin")
    if not m:
        return NAN
    pos = m["pos"].get(day)
    if pos is None or pos < back:
        return NAN
    prev_day = m["dates"][pos - back]
    cur = _num((m["data"].get(day) or {}).get(code))
    prev = _num((m["data"].get(prev_day) or {}).get(code))
    if not (math.isfinite(cur) and math.isfinite(prev)) or prev <= 0:
        return NAN
    return cur / prev - 1


def candidate_features(alt: dict, code: str, day: str) -> dict:
    """一只股票在某日的全部原始候选因子；缺失一律 NaN。"""
    out = {
        "adx14": _tech(alt, "dmi_adx_bfq", code, day),
        "cci14": _tech(alt, "cci_bfq", code, day) / 100.0,
        "mfi14": _tech(alt, "mfi_bfq", code, day),
        "bias6": _tech(alt, "bias1_bfq", code, day),
        "wr14": _tech(alt, "wr_bfq", code, day),
        "gross_margin": _fina(alt, code, day, "grossprofit_margin"),
        "net_margin": _fina(alt, code, day, "netprofit_margin"),
        "debt_ratio": _fina(alt, code, day, "debt_to_assets"),
        "roe_yoy": _fina(alt, code, day, "roe_yoy"),
        "profit_yoy": _fina(alt, code, day, "netprofit_yoy"),
        "revenue_yoy": _fina(alt, code, day, "or_yoy"),
        "rc_cov_30": _analyst(alt, code, day, "rc_cov_30"),
        "rc_org_30": _analyst(alt, code, day, "rc_org_30"),
        "rc_eps_rev_90": _analyst(alt, code, day, "rc_eps_rev_90"),
        "rc_buy_30": _analyst(alt, code, day, "rc_buy_30"),
        "chip_cost15": NAN,
        "chip_cost85": NAN,
        "margin_chg_5d": _margin(alt, code, day, 5),
        "margin_chg_20d": _margin(alt, code, day, 20),
        "forecast_pct": NAN,
        "bp": NAN, "sp": NAN, "div_yield": NAN, "ln_total_mv": NAN,
    }

    pdi = _tech(alt, "dmi_pdi_bfq", code, day)
    mdi = _tech(alt, "dmi_mdi_bfq", code, day)
    out["dmi_dir"] = (pdi - mdi) / (pdi + mdi) if (pdi + mdi) > 0 else NAN

    k = _tech(alt, "kdj_k_bfq", code, day)
    d = _tech(alt, "kdj_d_bfq", code, day)
    out["kdj_j"] = 3 * k - 2 * d if math.isfinite(k) and math.isfinite(d) else NAN

    eps = _fina(alt, code, day, "eps")
    ocfps = _fina(alt, code, day, "ocfps")
    out["ocf_to_eps"] = (ocfps / eps) if (eps and abs(eps) > 0.01) else NAN

    chip = (alt.get("chips") or {}).get(day, {}).get(code)
    if chip:
        out["chip_cost15"], out["chip_cost85"] = _num(chip[0]), _num(chip[1])

    ev = (alt.get("events") or {}).get(day, {}).get(code) or {}
    out["forecast_pct"] = _num(ev.get("fc_pct"))

    pb = _basic(alt, "pb", code, day)
    ps = _basic(alt, "ps_ttm", code, day)
    mv = _basic(alt, "total_mv", code, day)
    out["bp"] = (1.0 / pb) if pb > 0 else NAN
    out["sp"] = (1.0 / ps) if ps > 0 else NAN
    out["div_yield"] = _basic(alt, "dv_ttm", code, day)
    out["ln_total_mv"] = math.log(mv) if mv > 0 else NAN

    return out
