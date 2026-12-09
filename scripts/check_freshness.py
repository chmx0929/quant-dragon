#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""选股数据新鲜度检查（带重试）。供 20:00 主选股在出错时兜底。

★ 2026-12-09 扩到 **18 类**：原 12 类 + 分钟/公告/龙虎榜机构/股东户数/筹码/两融。
★ 2026-12-05 扩到 12 类。事故驱动：12-04 炸板池未更新却被判「就绪」，
  情绪分把缺失的炸板当 0 ⇒ 封板率虚高 ⇒ 情绪分 19→31。炸板池现在必须一起校验。

检查项与容差（相对「应达到的最新交易日」）：
  日线 / 行业ETF / 概念 / 市值 / 涨停池 / 炸板池 / 跌停池 / 复权因子  → 必须 = 目标日
  分钟            → 主数据；允许落后 1 天（WARN），超过 1 天按分钟未发布处理（不阻断主信号）
  竞价            → 允许 = 目标日（盘后）；若目标日竞价尚未发布，落后 1 天仅 WARN
  龙虎榜 / 资金流 → 允许落后 1 天（交易所/接口 T+1 发布）
  THS 指数日线    → 允许落后 1 天（同花顺更新较晚）

用法：
  python scripts/check_freshness.py
  python scripts/check_freshness.py --retry 3 --wait 300
退出码：0 全部就绪（WARN 不影响）；3 有 HARD 项落后（打印哪一项差几天）
"""
from __future__ import annotations
import argparse, pickle, sys, time
from datetime import datetime
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))

# 项名 -> 允许落后天数（0=必须与目标日一致）；超过则记 HARD（除非标记 WARN 级别）
SPEC = {
    "日线": 0, "行业ETF": 0, "概念": 0, "市值": 0,
    "涨停池": 0, "炸板池": 0, "跌停池": 0, "复权因子": 0,
    "竞价": 1, "龙虎榜": 1, "资金流": 1, "THS指数": 1,
    # 2026-12-09：分钟/研究辅助数据纳入检查；分钟是 P01 尾盘过滤的主数据。
    "分钟": 1, "公告": 1, "龙虎榜机构": 1, "股东户数": 5, "筹码": 1, "两融": 1,
}


def _last_date_of_pkl_series(p: Path, inner: str = "dates") -> str:
    d = pickle.loads(p.read_bytes())
    if not isinstance(d, dict) or not d:
        return "无"
    v = next(iter(d.values()))
    if isinstance(v, dict) and inner in v and v[inner]:
        return str(v[inner][-1])
    return max(d) if all(isinstance(k, str) for k in d) else "?"


def latest() -> dict:
    out: dict[str, str] = {}
    try:
        c = sorted((ROOT / "data" / "backtest" / "cache").glob("marketx_20220104_*.pkl"))
        out["日线"] = str(c[-1].stem).split("_")[-1] if c else "无"
    except Exception as exc:  # noqa: BLE001
        out["日线"] = f"读取失败({type(exc).__name__})"
    for name, path, inner in (
        ("行业ETF", "data/etf/industry_etf.pkl", "dates"),
        ("概念", "data/ths/concept_daily.pkl", "dates"),
    ):
        try:
            out[name] = _last_date_of_pkl_series(ROOT / path, inner)
        except Exception as exc:  # noqa: BLE001
            out[name] = f"读取失败({type(exc).__name__})"
    try:
        _ends = []
        for f in (ROOT / "data" / "alt").glob("basic_*.pkl"):
            _parts = f.stem.split("-")
            if len(_parts) == 2 and _parts[1].isdigit():
                _ends.append(_parts[1])
        out["市值"] = max(_ends) if _ends else "无"
    except Exception as exc:  # noqa: BLE001
        out["市值"] = f"读取失败({type(exc).__name__})"
    for name, path in (("涨停池", "data/limit/limit_list.pkl"),
                       ("炸板池", "data/limit/limit_list_z.pkl"),
                       ("跌停池", "data/limit/limit_list_d.pkl"),
                       ("龙虎榜", "data/alt/top_list.pkl"),
                       ("资金流", "data/alt/moneyflow.pkl"),
                       ("复权因子", "data/adj/adj_factor.pkl"),
                       ("竞价", "data/auction/auction_o.pkl")):
        try:
            out[name] = _last_date_of_pkl_series(ROOT / path)
        except Exception as exc:  # noqa: BLE001
            out[name] = f"读取失败({type(exc).__name__})"
    try:
        idx = pickle.loads((ROOT / "data" / "ths" / "idx_daily.pkl").read_bytes())
        out["THS指数"] = max(max(v) for v in idx.values() if v)
    except Exception as exc:  # noqa: BLE001
        out["THS指数"] = f"读取失败({type(exc).__name__})"
    # 分钟：全市场 progress 的最大 done_end（每日 20:00 由 refresh_minutes_daily 补齐）
    try:
        _ends = []
        for f in (ROOT / "data" / "minute").glob("backfill_progress_all_*.json"):
            import json as _json
            d = _json.loads(f.read_text(encoding="utf-8"))
            _ends.extend(str(v.get("done_end") or "") for v in d.values())
        out["分钟"] = max(x for x in _ends if x) if any(_ends) else "无"
    except Exception as exc:  # noqa: BLE001
        out["分钟"] = f"读取失败({type(exc).__name__})"
    # 研究/辅助数据：取各文件最新日期
    def _latest_any(pattern: str) -> str:
        vals = []
        for f in (ROOT / "data" / "alt").glob(pattern):
            try:
                d = pickle.loads(f.read_bytes())
                if isinstance(d, dict) and d:
                    vals.append(max(str(k) for k in d))
            except Exception:
                continue
        return max(vals) if vals else "无"
    out["公告"] = _latest_any("anns_*.pkl")
    out["龙虎榜机构"] = _latest_any("top_inst_*.pkl")
    out["股东户数"] = _latest_any("holdernumber_*.pkl")
    out["筹码"] = _latest_any("cyq_*.pkl")
    out["两融"] = _latest_any("margin_*.pkl")
    return out


def expected_day() -> str:
    """应达到的最新交易日：交易日 16:00 后 = 今天，否则 = 上一交易日。"""
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    today = datetime.now().strftime("%Y%m%d")
    cal = pro.trade_cal(exchange="SSE", start_date="20261101", end_date=today)
    opens = sorted(str(r["cal_date"]) for _, r in cal.iterrows() if int(r["is_open"]) == 1)
    if not opens:
        return today
    if opens[-1] == today and datetime.now().hour < 16:
        return opens[-2]
    return opens[-1]


def _lag(cur: str, exp: str) -> int:
    """cur 比 exp 落后几个「日历日」；无法比较返回 -1。"""
    try:
        a = datetime.strptime(cur, "%Y%m%d")
        b = datetime.strptime(exp, "%Y%m%d")
        return (b - a).days
    except Exception:  # noqa: BLE001
        return -1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--retry", type=int, default=0)
    ap.add_argument("--wait", type=int, default=300, help="每次重试间隔秒")
    ap.add_argument("--quiet-warn", action="store_true", help="只打印 HARD 项")
    a = ap.parse_args()
    try:
        exp = expected_day()
    except Exception as exc:  # noqa: BLE001
        print(f"无法取交易日历（{type(exc).__name__}: {exc}），跳过比较，按单次检查处理")
        exp = ""
    for i in range(a.retry + 1):
        cur = latest()
        hard, warn = {}, {}
        for k, v in cur.items():
            if not exp or not isinstance(v, str) or not v.isdigit():
                continue
            lag = _lag(v, exp)
            tol = SPEC.get(k, 0)
            if lag > tol:
                (hard if tol == 0 else warn)[k] = (v, lag)
        line = " ".join(f"{k}={v}" for k, v in cur.items())
        print(f"[检查 {i+1}/{a.retry+1}] 目标 {exp or '-'} | {line}")
        if warn:
            print("[WARN] " + ", ".join(f"{k}={v}(落后{lag}天)" for k, (v, lag) in warn.items()))
        if not hard:
            print("[OK] 关键数据均已就绪")
            return 0
        if i < a.retry:
            print(f"[落后] {', '.join(hard)} — {a.wait} 秒后重试", flush=True)
            time.sleep(a.wait)
    print("[FAIL] 数据未就绪：" + ", ".join(f"{k}={v}" for k, (v, _) in hard.items()), file=sys.stderr)
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
