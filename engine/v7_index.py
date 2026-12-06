# -*- coding: utf-8 -*-
"""上证指数（000001.SH）日线取数 —— **唯一实现**，回测与实盘共用。

为什么要有这个模块
------------------
2026-12-06 审计（P0-3）：`topdown_v9.py、pick_v7.py、exit_v7.py` 三处**各自**在运行时
直调 Tushare `pro.index_daily()`。后果有两层：

  1. **不可复现**：供应商修订历史指数（除权/更正）后，同一条回测命令会跑出不同数字，
     而产物 `meta` 里只记了日线 cache 的 mtime，没有任何线索指向「指数是哪天取的」。
  2. **不可离线**：CI/复盘/断网环境直接失败；明明 `data/index/sse_daily.pkl` 已有
     1215 个交易日（含 amount）却没人用。

口径（三条硬约定）
------------------
· 本地 pkl 结构：`{YYYYMMDD: {close, open, high, low, amount}}`，amount 单位 = **千元**
  （与 Tushare `index_daily` 一致）⇒ 转「亿元」要 `/1e5`。
· **本地优先**：本地覆盖 `days[0]..days[-1]` 时只用本地（可离线、可复现）。
· **缺口回补**：本地缺尾段时，用 Tushare 补缺并**只补不覆盖**（已存在的日子永远用本地），
  同时在返回值 `info` 里写明 `source="local+tushare(gap)"` 与缺口区间，禁止静默混源。
  本地没有任何数据且 Tushare 也不可用 ⇒ 抛 `RuntimeError`（fail-closed，不出假信号）。
"""
from __future__ import annotations

import pickle
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SSE_PKL = ROOT / "data" / "index" / "sse_daily.pkl"


def _load_local(path: Path = SSE_PKL) -> dict:
    if not path.exists():
        return {}
    try:
        d = pickle.loads(path.read_bytes())
    except Exception:  # noqa: BLE001
        return {}
    return d if isinstance(d, dict) else {}


def _fetch_tushare(start: str, end: str) -> dict:
    """取数（仅缺口回补用）。失败抛异常，由调用方决定是否降级。"""
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    df = pro.index_daily(ts_code="000001.SH", start_date=start, end_date=end)
    out = {}
    for _, r in df.iterrows():
        out[str(r["trade_date"])] = {
            "close": float(r["close"]), "open": float(r["open"]),
            "high": float(r["high"]), "low": float(r["low"]),
            "amount": float(r.get("amount") or 0),
        }
    return out


def load_sse(days: list[str], *, allow_tushare: bool = True,
             path: Path = SSE_PKL) -> tuple[list[float], list[float], dict]:
    """返回 (close 列表, 成交额亿元 列表, info)，与 `days` 逐位对齐（缺日给 nan）。

    info: {"source", "path", "mtime", "last_day", "gap": [start,end] | None}
    """
    import math

    local = _load_local(path)
    gap = None
    source = "local"
    if allow_tushare and (not local or (days and (days[0] not in local or days[-1] not in local))):
        _start = min([d for d in days] + list(local)) if (days or local) else days[0]
        _end = max([d for d in days] + list(local)) if (days or local) else days[-1]
        try:
            fetched = _fetch_tushare(_start, _end)
            if local:
                gap = [min(fetched), max(fetched)] if fetched else None
                merged = dict(fetched)
                merged.update(local)          # ★ 只补不覆盖：本地优先
                local = merged
                source = "local+tushare(gap)"
            else:
                local = fetched
                source = "tushare"
        except Exception:  # noqa: BLE001
            if not local:
                raise RuntimeError(
                    "上证指数不可用：本地 data/index/sse_daily.pkl 缺失，且 Tushare 取数失败")
    if not local:
        raise RuntimeError("上证指数不可用：本地 data/index/sse_daily.pkl 为空")
    cl, amt = [], []
    for d in days:
        q = local.get(d) or {}
        c = q.get("close")
        a = q.get("amount")
        cl.append(float(c) if c else math.nan)
        amt.append(float(a) / 1e5 if a else math.nan)   # 千元 → 亿元
    info = {
        "source": source,
        "path": str(path),
        "mtime": _mtime(path),
        "last_day": max(local) if local else None,
        "gap": gap,
    }
    return cl, amt, info


def _mtime(p: Path) -> str:
    try:
        import datetime as _dt
        return _dt.datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")
    except Exception:  # noqa: BLE001
        return ""
