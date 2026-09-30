# -*- coding: utf-8 -*-
"""日线历史统一取数层 —— 用「一次多票」替代「逐票调用」。

问题
----
quant/screen/candidate.py 与 scripts/low_absorb.py 会对**每只题材成分股**单独调
`pro.daily(ts_code=...)`：一个 200 只成分的题材 ≈ 200 次请求（480 次/分钟限流下约 25 秒），
而 engine/theme_pick.py 一个题材要跑两条路径（低吸 + 强势股），量级再翻一倍。

做法（按请求数择低）
--------------------
1. **多票合并**：tushare 支持 `ts_code="a,b,c"`，代码切 50 只一批 → `ceil(N/50)` 次请求。
   200 只成分从 200 次降到 4 次。
2. **按交易日**：`pro.daily(trade_date=d)` 一次拿回全市场，D 个交易日 = D 次请求。
   仅当 `ceil(N/50) > D` 时才更划算（A 股全市场 5400 只 / 50 = 108 批，故只在
   超长窗口下才会走到这条分支，作为兜底保留）。
3. **进程内 memo + 磁盘缓存**：同一进程的多个题材共享；跨进程复用
   `data/daily/<code>.json`（与 quant/gate/ma_timing.py 原有缓存**同路径同格式**，
   且写盘时按 trade_date 取并集，缓存只会变大不会变小）。

对外只有一个入口：
    load_history(pro, codes, start, end) -> {code: [按 trade_date 升序的原始记录]}
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DAILY_DIR  # noqa: E402

# 单次 ts_code 批量上限。量价模块已验证 60 只可用，取 50 留余量。
CHUNK = 50

# 规范化后的字段顺序（与 data/daily/*.json 既有 200 个缓存文件完全一致）
_FIELDS = ("ts_code", "trade_date", "open", "high", "low", "close",
           "pre_close", "change", "pct_chg", "vol", "amount")

_mem: dict[str, list[dict]] = {}          # code -> rows（进程内缓存）
_days_mem: dict[tuple[str, str], list[str]] = {}


def _norm_record(rec: dict) -> dict:
    """把 tushare 的 numpy 标量转成原生 Python 类型，保证 json.dumps 可用。"""
    out = {"ts_code": str(rec.get("ts_code") or ""),
           "trade_date": str(rec.get("trade_date") or "")}
    for k in _FIELDS[2:]:
        try:
            out[k] = float(rec.get(k))
        except (TypeError, ValueError):
            out[k] = 0.0
    return out


def _cache_path(code: str) -> Path:
    return DAILY_DIR / f"{code.replace('.', '_')}.json"


def _read_disk(code: str) -> list[dict]:
    p = _cache_path(code)
    if not p.exists():
        return []
    try:
        rows = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    return [r for r in rows if isinstance(r, dict) and r.get("trade_date")] if rows else []


def _write_disk(code: str, rows: list[dict]) -> None:
    try:
        DAILY_DIR.mkdir(parents=True, exist_ok=True)
        _cache_path(code).write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def _merge(old: list[dict], new: list[dict]) -> list[dict]:
    """按 trade_date 取并集（新数据覆盖旧数据），返回升序结果。"""
    by = {str(r["trade_date"]): r for r in old}
    for r in new:
        by[str(r["trade_date"])] = r
    return [by[d] for d in sorted(by)]


def _covers(rows: list[dict], start: str, end: str) -> bool:
    return bool(rows) and rows[0]["trade_date"] <= start and rows[-1]["trade_date"] >= end


def trade_days(pro, start: str, end: str) -> list[str]:
    """交易日列表（进程内缓存 + 限流器缓存）。"""
    key = (start, end)
    if key in _days_mem:
        return _days_mem[key]
    try:
        cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
        days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    except Exception:  # noqa: BLE001
        days = []
    _days_mem[key] = days
    return days


def _fetch_multi(pro, codes: list[str], start: str, end: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for i in range(0, len(codes), CHUNK):
        chunk = codes[i:i + CHUNK]
        try:
            df = pro.daily(ts_code=",".join(chunk), start_date=start, end_date=end)
        except Exception as e:  # noqa: BLE001
            print(f"[history] 批量日线失败({len(chunk)} 只): {str(e)[:80]}", file=sys.stderr)
            continue
        for rec in (df.to_dict("records") if len(df) else []):
            r = _norm_record(rec)
            if r["ts_code"]:
                out.setdefault(r["ts_code"], []).append(r)
    for rows in out.values():
        rows.sort(key=lambda r: r["trade_date"])
    return out


def _fetch_by_day(pro, days: list[str], wanted: set[str]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for d in days:
        try:
            df = pro.daily(trade_date=d)
        except Exception as e:  # noqa: BLE001
            print(f"[history] {d} 全市场日线失败: {str(e)[:80]}", file=sys.stderr)
            continue
        for rec in (df.to_dict("records") if len(df) else []):
            c = str(rec.get("ts_code") or "")
            if c in wanted:
                out.setdefault(c, []).append(_norm_record(rec))
    for rows in out.values():
        rows.sort(key=lambda r: r["trade_date"])
    return out


def load_history(pro, codes, start: str, end: str,
                 persist: bool = True) -> dict[str, list[dict]]:
    """取多只票在 [start, end] 的日线，返回 {code: [升序原始记录]}。

    缺失的票不会被跳过 —— 值为空列表，调用方自行判断。
    """
    start, end = str(start), str(end)
    want = [str(c) for c in codes]
    result: dict[str, list[dict]] = {}
    todo: list[str] = []

    for c in want:
        rows = _mem.get(c)
        if rows is None:
            rows = _read_disk(c)
            _mem[c] = rows
        if _covers(rows, start, end):
            result[c] = [r for r in rows if start <= r["trade_date"] <= end]
        else:
            todo.append(c)

    if not todo:
        return result

    n_chunks = math.ceil(len(todo) / CHUNK)
    fetched: dict[str, list[dict]]
    days: list[str] = []
    if n_chunks > 5:                       # 只有批量足够大才值得多算一次交易日历
        days = trade_days(pro, start, end)
    if days and len(days) < n_chunks:
        fetched = _fetch_by_day(pro, days, set(todo))
    else:
        fetched = _fetch_multi(pro, todo, start, end)

    for c in todo:
        rows = _merge(_mem.get(c) or [], fetched.get(c, []))
        _mem[c] = rows
        if rows and persist:
            _write_disk(c, rows)
        result[c] = [r for r in rows if start <= r["trade_date"] <= end]

    return result


def load_one(pro, code: str, start: str, end: str,
             persist: bool = True) -> list[dict]:
    """单票便捷入口。"""
    return load_history(pro, [code], start, end, persist=persist).get(str(code), [])


def clear_memory() -> None:
    """清空进程内缓存（测试用）。"""
    _mem.clear()
    _days_mem.clear()
