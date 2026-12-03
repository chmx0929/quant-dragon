#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""财务数据的 **PIT（point-in-time）** 取用（2026-11-03）。

为什么要单独一个模块
------------------
线上推荐会过「四条件」：ROE>0 且 归母净利>0、经营现金流净额>0、PE 三年分位<50。
但**回测里一条都没有**（回测是纯量价选票）⇒ 回测的 +98.48% 与"线上真实推荐"
之间缺一座桥。要补这座桥，第一件事是拿到**不含未来信息**的财务数据。

★ PIT 的关键：只能用 `ann_date <= 信号日` 的记录。
  用 `end_date`（报告期）对齐是典型的前视偏差 —— 2025 年报可能 2026-04 才公告，
  在 2025-12 就用它是"偷看"。所以本模块的索引键一律是 **ann_date**。

数据源与限制
------------
`pro.fina_indicator` / `income` / `cashflow` 在**当前权限下必须逐只传 ts_code**
（按 period 批量取会报「必填参数, ts_code」）。因此本模块只适合
"给已交易的少量票补财务数据"，不适合全市场扫描。全市场版本需要 VIP 权限。

缓存：`data/fund/fin_cache/<ts_code>.json`（季度数据变动慢，按需刷新用 refresh=True）。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "fund" / "fin_cache"

#: 取最近多少个报告期（12 期 ≈ 3 年，覆盖绝大多数 PIT 查询）
MAX_PERIODS = 12
# ★ 2026-11-14：原写死 2026 ⇒ 2027 年起新报告期不会被取到（静默）。改为运行时年份。
END_YEAR = datetime.now().year

#: 单接口失败计数（不应中断整只票，但必须留痕；闸门 P2-H 禁止裸 pass）
_FALLBACKS = {"fin_failed": 0, "income_failed": 0, "cashflow_failed": 0}


def periods_back(n: int = MAX_PERIODS, end_year: int = END_YEAR) -> list[str]:
    """最近的 n 个季度末（降序）。"""
    out: list[str] = []
    for y in range(end_year, end_year - 5, -1):
        for md in ("1231", "0930", "0630", "0331"):
            out.append(f"{y}{md}")
            if len(out) >= n:
                return out
    return out


def _num(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def fetch_one(pro, code: str, periods: list[str] | None = None,
              refresh: bool = False) -> list[dict]:
    """取一只票的财务记录（按 ann_date 升序），带磁盘缓存。

    periods: 只取这些报告期（降序）。None ⇒ 最近 MAX_PERIODS 期。
    ★ 传入按"该股交易日期"算出的最小必要集合，可把接口调用量降一个量级
      （12 期 × 3 接口 = 36 次/票 → 4~5 期 ≈ 12~15 次/票）。
    """
    CACHE.mkdir(parents=True, exist_ok=True)
    cp = CACHE / f"{code}.json"
    if cp.exists() and not refresh:
        try:
            return json.loads(cp.read_text(encoding="utf-8"))
        except (ValueError, OSError) as e:
            print(f"[fin] 缓存损坏，重新取 {code}（{type(e).__name__}）", file=sys.stderr)

    recs: dict[str, dict] = {}
    for p in (periods or periods_back()):
        # ① ROE（fina_indicator）
        try:
            fi = pro.fina_indicator(ts_code=code, period=p,
                                    fields="ts_code,ann_date,end_date,roe")
            for _, r in (fi.iterrows() if fi is not None and len(fi) else []):
                ann = str(r.get("ann_date") or "")
                if not ann or ann == "None":
                    continue
                rec = recs.setdefault(ann, {"ann_date": ann,
                                            "end_date": str(r.get("end_date") or ""),
                                            "roe": None, "net_profit": None, "ocf": None})
                rec["roe"] = _num(r.get("roe"))
        except Exception as e:  # noqa: BLE001
            _FALLBACKS["fin_failed"] += 1
            print(f"[fin] fina_indicator 失败 {code} {p}：{type(e).__name__}", file=sys.stderr)

        # ② 归母净利（income）
        try:
            inc = pro.income(ts_code=code, period=p,
                             fields="ts_code,ann_date,end_date,n_income_attr_p")
            for _, r in (inc.iterrows() if inc is not None and len(inc) else []):
                ann = str(r.get("ann_date") or "")
                if ann in recs:
                    recs[ann]["net_profit"] = _num(r.get("n_income_attr_p"))
        except Exception as e:  # noqa: BLE001
            _FALLBACKS["income_failed"] += 1
            print(f"[fin] income 失败 {code} {p}：{type(e).__name__}", file=sys.stderr)

        # ③ 经营现金流净额（cashflow）
        try:
            cf = pro.cashflow(ts_code=code, period=p,
                              fields="ts_code,ann_date,end_date,n_cashflow_act")
            for _, r in (cf.iterrows() if cf is not None and len(cf) else []):
                ann = str(r.get("ann_date") or "")
                if ann in recs:
                    recs[ann]["ocf"] = _num(r.get("n_cashflow_act"))
        except Exception as e:  # noqa: BLE001
            _FALLBACKS["cashflow_failed"] += 1
            print(f"[fin] cashflow 失败 {code} {p}：{type(e).__name__}", file=sys.stderr)

    out = [recs[k] for k in sorted(recs)]
    cp.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


def latest_asof(records: list[dict], date: str) -> dict | None:
    """取 `ann_date <= date` 中最新的一条（PIT）。date 为 YYYYMMDD。"""
    best = None
    for r in records:
        ann = str(r.get("ann_date") or "")
        if ann and ann <= str(date):
            if best is None or ann > str(best.get("ann_date")):
                best = r
    return best


def conditions(rec: dict | None) -> dict:
    """把一条财务记录换算成两个布尔条件（线上四条件的第 2、3 条）。

    - `profit_ok`：ROE>0 且 归母净利>0
    - `ocf_ok`   ：经营现金流净额>0（累计口径，与线上"最新齐全期"一致）
    缺失一律按 **False**（fail-closed：宁可少买，不可用缺失冒充通过）。
    """
    if not rec:
        return {"profit_ok": False, "ocf_ok": False, "missing": True}
    roe, np_, ocf = rec.get("roe"), rec.get("net_profit"), rec.get("ocf")
    return {
        "profit_ok": bool(roe is not None and np_ is not None and roe > 0 and np_ > 0),
        "ocf_ok": bool(ocf is not None and ocf > 0),
        "missing": roe is None or np_ is None or ocf is None,
    }


# ============================================================ PE 三年分位（第 4 条）
#: PE 序列缓存目录（`daily_basic.pe_ttm`，按小时粒度更新，历史不变 ⇒ 一次取完即可）
PE_CACHE = ROOT / "data" / "fund" / "pe_cache"
PE_START = "20200101"      # 取到 2020 起，保证任意成交日都能回溯 3 年（750 交易日）
# ★ 2026-11-14：原写死 "20261027" ⇒ 新建 PE 缓存永久只到该日、三年分位不再含最新交易日。
#   改为运行时日期；已落盘的旧缓存仍是旧终点（pe_ttm 历史不变，需要新数据时用 refresh=True）。
PE_END = datetime.now().strftime("%Y%m%d")
PE_WINDOW = 750            # 3 年 ≈ 750 交易日


def fetch_pe(pro, code: str, refresh: bool = False) -> dict[str, float]:
    """单票 PE(TTM) 日序列 {trade_date: pe_ttm}，带磁盘缓存。"""
    PE_CACHE.mkdir(parents=True, exist_ok=True)
    cp = PE_CACHE / f"{code}.json"
    if cp.exists() and not refresh:
        try:
            return json.loads(cp.read_text(encoding="utf-8"))
        except (ValueError, OSError) as e:
            print(f"[pe] 缓存损坏，重取 {code}（{type(e).__name__}）", file=sys.stderr)
    out: dict[str, float] = {}
    try:
        df = pro.daily_basic(ts_code=code, start_date=PE_START, end_date=PE_END,
                             fields="trade_date,pe_ttm")
        for _, r in (df.iterrows() if df is not None and len(df) else []):
            v = _num(r.get("pe_ttm"))
            if v is not None:
                out[str(r.get("trade_date"))] = v
    except Exception as e:  # noqa: BLE001
        _FALLBACKS["pe_failed"] = _FALLBACKS.get("pe_failed", 0) + 1
        print(f"[pe] daily_basic 失败 {code}：{type(e).__name__}", file=sys.stderr)
        return out
    cp.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


def pe_pct_3y(series: dict[str, float], date: str, window: int = PE_WINDOW) -> float | None:
    """`date` 当日的 PE 在其过去 `window` 个交易日中的分位（0~100）。

    ★ 只统计 pe_ttm > 0 的样本（亏损股的负 PE 没有分位意义，与线上同口径）。
    数据不足（< window 的一半）返回 None ⇒ 由调用方按 fail-closed 处理。
    """
    ks = sorted(k for k in series if k <= str(date))
    if not ks:
        return None
    cur = series.get(ks[-1])
    if cur is None or cur <= 0:
        return None
    hist = [series[k] for k in ks[-window:] if series.get(k) is not None and series[k] > 0]
    if len(hist) < window // 2:
        return None
    below = sum(1 for x in hist if x < cur)
    return round(below / len(hist) * 100.0, 2)
