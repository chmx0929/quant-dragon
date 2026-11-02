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
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "fund" / "fin_cache"

#: 取最近多少个报告期（12 期 ≈ 3 年，覆盖绝大多数 PIT 查询）
MAX_PERIODS = 12
END_YEAR = 2026          # 数据窗口止于 2026-10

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
