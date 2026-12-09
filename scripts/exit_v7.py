#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v7 持仓卖点判定（实盘执行端）。

收盘时使用指定交易日可见的行情、板块数据和持仓，判断大盘破位、个股破均线或放量跌、
板块连弱、板块放量跌和板块大跌。规则及阈值取自 config/v7.py 和 engine/v7_exit.py。
买入当天允许生成卖单，最早下一交易日卖出。情绪抑制只影响新发生的常规个股、板块信号。
尚未成交的卖单保留其首次触发日和全部触发原因；以实际成交流水确认平仓和新仓资金。

每日结果分别归档，供次日开盘和历史回放使用。fill_hint 是根据当日收盘条件给出的提示，
下一开盘成交资格及成交价在撮合时确认。逐笔和卖后诊断见 docs/BACKTEST_DETAIL.md。

用法
----
    python scripts/exit_v7.py                       # 判定最新已完成交易日
    python scripts/exit_v7.py --date 20261201       # 指定判定日
    python scripts/exit_v7.py --json                # 只输出 JSON
    python scripts/exit_v7.py --positions other.json --no-tushare   # 离线/离线校验

退出码：0 正常（无论有无卖点）；2 无可判定数据；3 数据新鲜度不足；5 持仓文件缺失。
"""
from __future__ import annotations

import argparse
import json
import pickle
import os
import tempfile
from filelock import FileLock
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))

CACHE_GLOB = "marketx_20220104_*.pkl"


def _quiet_nanmean(arr, axis=0):
    """静默 nanmean：新股/停牌列整段 NaN 时 numpy 会发 RuntimeWarning，属预期。"""
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmean(arr, axis=axis)
LIVE_CACHE = ROOT / "data" / "backtest" / "cache" / "marketx_live.pkl"
IND = ROOT / "research" / "selection_lab" / "industry_map.pkl"
ETF_PKL = ROOT / "data" / "etf" / "industry_etf.pkl"
POS_FILE = ROOT / "data" / "live" / "v7_positions.json"
OUT = ROOT / "reports" / "exit_v7.json"

# 卖出阈值取自 config/v7.py，正式回测使用相同默认值。
from config import v7 as _V7
from config import v7 as V7  # noqa: F401  ← 2026-12-07 端到端演练发现：正文用 V7.* 但只导入了 _V7
# ★ 2026-12-05：卖点规则收进 `engine.v7_exit.decide()`（唯一实现）。
#   本文件只负责「准备数据 → 调 decide → 拼输出」，不再自己写规则，
#   避免与 check_sell_v7 / 回测内核再次分叉（2026-12-04 已因分叉出过三次事故）。
from engine.v7_exit import ExitState, decide, lost_bull, prior_stock_ma, quote_price

DUMP_VOL_MULT = _V7.EXIT_DUMP_VOL_MULT    # 放量倍数（config 单一源，2026-12-04 起 1.5）
SEC_WEAK_DAYS = _V7.EXIT_SEC_WEAK_DAYS    # 板块连续走弱天数
SEC_DROP_PCT = _V7.EXIT_SEC_DROP_PCT      # 板块单日跌幅阈值（%）
MA_WIN = _V7.EXIT_MA_WINDOW               # 破 MA 判定的均线窗口
SENT_HOLD_MAX = _V7.SENT_HOLD_MAX         # 情绪 > 此值 ⇒ 暂缓卖出（<0 = 关闭）
SENT_LAG = _V7.SENT_LAG                   # 用滞后几天的分数（1 = 前一交易日，无前视）


def _resolve_cache() -> Path:
    if LIVE_CACHE.exists():
        return LIVE_CACHE
    cands = sorted((ROOT / "data" / "backtest" / "cache").glob(CACHE_GLOB))
    if not cands:
        raise SystemExit("无 marketx 缓存")
    return cands[-1]


def latest_completed_trading_day(now=None) -> str | None:
    """最近一个**已收盘**的交易日（15:00 前视为前一交易日）。"""
    from datetime import datetime, time as dtime

    now = now or datetime.now()
    today = now.strftime("%Y%m%d")
    try:
        from scripts.backtest_ab_tx import _pro
        pro = _pro()
        start = (now.replace(day=1)).strftime("%Y%m%d")
        cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=today)
        opens = sorted(str(r["cal_date"]) for _, r in cal.iterrows() if int(r["is_open"]) == 1)
    except Exception:  # noqa: BLE001
        return None
    if not opens:
        return None
    if opens[-1] < today:
        return opens[-1]
    # 今天就是交易日：15:00 后才算已完成
    return opens[-1] if now.time() >= dtime(15, 0) else (opens[-2] if len(opens) > 1 else None)


def _market_series(pro, days: list[str]) -> np.ndarray:
    """上证收盘序列 —— 与回测/选股同源（本地 pkl 优先，缺口才补 Tushare）。

    ★ 2026-12-06（P0-3）：原先三处各自实调 `index_daily` ⇒ 不可离线、不可复现。
    `pro` 参数保留仅为了不破坏既有调用签名（不再使用）。
    """
    from engine.v7_index import load_sse
    cl, _amt, _info = load_sse(days)
    return np.array(cl, dtype=float)


def _limit_pct(code: str) -> float:
    """涨跌停幅度（%）。**只用于「可成交性提示」**，不参与任何买卖判定。

    主板 10% / 创业板·科创板 20% / 北交所 30%。
    ⚠ 未区分 ST（5% 或 2026-07 起的 10%）：本策略买入端已排除 ST，
      持仓中途戴帽属极端个案，此时提示会偏保守（少报），不改变卖点本身。
    """
    c = str(code or "")
    if c[:3] in ("300", "301", "688", "689"):
        return 20.0
    if c[:3] == "920" or c[:1] in ("4", "8"):
        return 30.0
    return 10.0


def _ma7(arr: np.ndarray) -> np.ndarray:
    n = len(arr)
    out = np.full(n, np.nan)
    for i in range(MA_WIN, n):
        seg = arr[i - MA_WIN:i]
        avg = prior_stock_ma(seg, MA_WIN)
        if avg is not None:
            out[i] = avg
    return out


def _fill_hint(code: str, close, pct, low) -> str | None:
    """收盘是否跌停（⇒ 次日「开盘卖出」可能执行不了）。仅提示，不改变 action。

    判据：跌幅接近该板涨跌停幅度 **且** 收盘价等于当日最低价（封死特征）。
    为什么不做精确跌停价：需要前收盘 × 四舍五入到分 + 各板规则，且分红除权日易错；
    本函数只承担「披露」职责，宁可保守（漏报）也不要误报成「肯定卖不出」。
    """
    try:
        c, p, lo = float(close), float(pct), float(low)
    except (TypeError, ValueError):
        return None
    if not (np.isfinite(c) and np.isfinite(p) and np.isfinite(lo)):
        return None
    lim = _limit_pct(code)
    if p <= -(lim - 0.3) and c <= lo * 1.0001:
        return (f"收盘跌停（{p:.2f}%，{lim:g}% 限制）：次日开盘可能跌停封死、"
                f"无法按开盘价成交")
    return None


def _upcoming_trading_days(start: str, n: int = 12, allow_tushare: bool = True) -> tuple[list[str], str]:
    """`start` **之后**的 n 个交易日（升序，不含 start）→ (日期列表, 来源)。

    ★ 2026-12-09（F1）：为什么需要它 —— 「持有满 3 个交易日」的真实执行日是
    **买入后第 4 个交易日开盘**（判定日 D+3 收盘 → 次日 D+4 09:30 卖）。网格实测
    `hold=2 → +842.70%` / `hold=4 → +823.94%` vs `hold=3 → +8221.63%`，
    即早一天与晚一天都掉约 90%。人肉数交易日极易数错一天，所以把日历直接印出来。

    来源分两档，**必须在输出里如实标注**：
      · `tushare`  —— 官方交易日历，已含节假日与调休；
      · `weekday`  —— 工作日近似（未校正节假日）。仅在日历取不到时兜底，
                      **不得**当作等价的日历使用。
    """
    from datetime import datetime, timedelta

    try:
        if not allow_tushare:
            raise RuntimeError("--no-tushare 已禁止联网取日历")
        from scripts.backtest_ab_tx import _pro
        pro = _pro()
        end = (datetime.strptime(start, "%Y%m%d") + timedelta(days=45)).strftime("%Y%m%d")
        cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
        opens = sorted(str(r["cal_date"]) for _, r in cal.iterrows() if int(r["is_open"]) == 1)
        fwd = [d for d in opens if d > start][:n]
        if len(fwd) >= 2:
            return fwd, "tushare"
    except Exception as e:  # noqa: BLE001
        print(f"[日历] 交易日历不可用（{type(e).__name__}）⇒ 退回工作日近似", file=sys.stderr)

    d = datetime.strptime(start, "%Y%m%d").date()
    out: list[str] = []
    while len(out) < n:
        d += timedelta(days=1)
        if d.weekday() < 5:
            out.append(d.strftime("%Y%m%d"))
    return out, "weekday"


def sell_calendar(hold_days, max_hold, fwd, action: str = "hold") -> dict:
    """把「持有满 N 个交易日」换算成日历（**纯函数，唯一实现**）。

    口径（与 `research/rebuild/exit_risk_factorial.risk_flags` 同源）
    --------------------------------------------------------------
    买入日收盘 = 第 0 日；`hold_days == max_hold` 的**当日收盘**判定，
    **次一交易日 09:30 开盘**卖出 ⇒ 「持有满 3 日」的真实卖出日是买入后第 4 个交易日。

    为什么单独抽出来：网格实测 `hold=2 → +842.70%` / `hold=4 → +823.94%` vs
    `hold=3 → +8221.63%`，早一天和晚一天**都掉约 90%**。这种 ±1 天的算术
    必须能被 selftest 直接钉住，而不是埋在 200 行的 judge() 里靠人眼复核。

    参数
    ----
    hold_days : 已持有交易日数（买入日=0）；None = 不可知
    max_hold  : config.P01_MAX_HOLD_DAYS；<=0 = 规则关闭
    fwd       : `_upcoming_trading_days(target)` 的结果，**不含**判定日
    action    : "sell" = 本日已触发卖点
    """
    out = {"hold_days": hold_days, "max_hold_days": int(max_hold or 0),
           "hold_days_left": None, "sell_signal_expected_date": None,
           "sell_date_expected": None, "sell_date_basis": None}
    if not fwd:
        out["sell_date_basis"] = "交易日历不可用，无法换算预计卖出日"
        return out
    mh = out["max_hold_days"]
    if hold_days is None:
        out["sell_date_basis"] = "买入日不在数据窗口内，无法换算持有天数"
        return out
    out["hold_days_left"] = max(0, mh - int(hold_days)) if mh > 0 else None

    if action == "sell":
        out.update(sell_signal_expected_date=None, sell_date_expected=fwd[0],
                   sell_date_basis="已触发卖点 → 次一交易日 09:30 开盘卖出")
        return out
    if mh <= 0:
        out["sell_date_basis"] = "最长持有规则已关闭（P01_MAX_HOLD_DAYS=0）"
        return out

    left = int(out["hold_days_left"])
    if left <= 0:
        # 已达上限却仍是 hold ⇒ 只可能是情绪抑制，或该卖点被 DISABLE_SELL_RULES 关闭
        out.update(sell_signal_expected_date=None, sell_date_expected=fwd[0],
                   sell_date_basis=f"已达最长持有上限，但本日卖点被抑制/关闭 ⇒ 次日 {fwd[0]} 再判")
        return out
    sig = fwd[left - 1]                       # 再持有 left 个交易日后到达判定日
    out.update(sell_signal_expected_date=sig,
               sell_date_expected=fwd[left] if left < len(fwd) else None,
               sell_date_basis=(f"若无更早卖点：持有满 {mh} 日于 {sig} 收盘判定，"
                                f"次一交易日开盘卖出（还需持有 {left} 个交易日）"))
    return out


def _atomic_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            json.dump(data, f, ensure_ascii=False, indent=1)
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def load_previous_exit(target: str, *, archive_dir=None, latest=None) -> dict | None:
    """取目标日前最近的成功快照。读兼容旧文件，历史回跑不读未来决策。"""
    archive = Path(archive_dir or OUT.parent / "exit_v7_history")
    last = Path(latest or OUT)
    choices = []
    archived = max((p for p in archive.glob("????????.json") if p.stem < target), default=None)
    if archived:
        choices.append(json.loads(archived.read_text(encoding="utf-8")))
    if last.exists():
        choices.append(json.loads(last.read_text(encoding="utf-8")))
    valid = [r for r in choices if r.get("status", "ok") in ("ok", "empty")
             and str(r.get("date") or "") < target and r.get("date") and not r.get("error")]
    return max(valid, key=lambda r: r["date"], default=None)


def save_exit_result(res: dict, *, archive_dir=None, latest=None) -> None:
    """成功与空仓快照按日保存，兼容最新文件不倒退。"""
    date = str(res.get("date") or "")
    if (len(date) != 8 or not date.isdigit() or res.get("error")
            or res.get("status", "ok") not in ("ok", "empty")):
        raise ValueError("仅可归档有效交易日的成功或空仓卖点判定")
    archive = Path(archive_dir or OUT.parent / "exit_v7_history")
    last = Path(latest or OUT)
    archive.mkdir(parents=True, exist_ok=True)
    with FileLock(str(archive / ".write.lock"), timeout=10):
        _atomic_json(archive / f"{date}.json", res)
        if not last.exists() or date >= str(json.loads(last.read_text(encoding="utf-8")).get("date") or ""):
            _atomic_json(last, res)


def carry_pending_exits(rows, previous_exit, target):
    """按当前仍有余额的持仓批次续挂；新买入与已平仓批次不继承。"""
    previous = previous_exit or {}
    date = str(previous.get("date") or "")
    if not date or date >= target or previous.get("error"):
        return
    pending = {(r["code"], str(r["entry_date"])): r for r in previous.get("positions", [])
               if r.get("action") == "sell" and r.get("entry_date") and r.get("code")}
    for row in rows:
        old = pending.get((row["code"], row["entry_date"]))
        if old and row["entry_date"] <= date:
            row.update(action="sell", rule=old.get("rule"), exit_rules=old.get("exit_rules") or [old.get("rule")],
                       exit_signal_date=old.get("exit_signal_date") or date, pending_exit=True,
                       reasons=old.get("reasons") or ["原卖单尚有未成交持仓"])


def judge(target: str, positions: list[dict], cache: Path, use_tushare: bool = True,
          previous_exit: dict | None = None, *, market: dict | None = None) -> dict:
    from config import v7 as V7

    mkt = market if market is not None else {str(k): v for k, v in pickle.loads(cache.read_bytes()).items()}
    all_days = sorted(d for d in mkt if d <= target)
    # 窗口与 pick_v7 同一口径，避免「选股用近一年、卖点用近四月」这种新的错配
    _need = V7.START_TDAYS
    if not all_days:
        return {"date": target, "error": f"截至 {target} 无交易日数据"}
    start = all_days[-min(_need, len(all_days))]
    days = [d for d in all_days if d >= start]
    if not days or days[-1] != target:
        return {"date": target, "error": f"判定日 {target} 不在日线数据内（最新 {days[-1] if days else '—'}）"}
    i = len(days) - 1

    # ★ 2026-12-04：情绪抑制输入（滞后 SENT_LAG 天，与回测 `_sd = days[i-a.sent_lag]` 同口径）。
    #   缺序列时 `_hold_lock=False` ⇒ 不抑制（fail-safe：宁可卖，不赌）。
    _SENT: dict[str, int] = {}
    try:
        _sp = ROOT / "data" / "sentiment" / "series.pkl"
        if _sp.exists():
            _SENT = {str(k): int(v) for k, v in pickle.loads(_sp.read_bytes()).items()}
    except Exception as _e:  # noqa: BLE001
        print(f"[情绪] 序列读取失败（{type(_e).__name__}），本次不抑制卖出", file=sys.stderr)
    _sd = days[i - SENT_LAG] if i - SENT_LAG >= 0 else target
    _sent_lag = _SENT.get(str(_sd))
    # 抑制与否交给 `decide()`（同一处逻辑）；这里只保留输入，供输出展示
    _hold_lock = (_sent_lag is not None and SENT_HOLD_MAX >= 0 and _sent_lag > SENT_HOLD_MAX)

    codes = sorted({c for d in all_days for c in (mkt.get(d) or {})})
    ci = {c: k for k, c in enumerate(codes)}
    n_d, n_c = len(days), len(codes)
    C = np.full((n_d, n_c), np.nan)
    A = np.full((n_d, n_c), np.nan)
    P = np.full((n_d, n_c), np.nan)
    L = np.full((n_d, n_c), np.nan)      # ★ S6：最低价，用于「收盘跌停 ⇒ 次日可能卖不出」
    for t, d in enumerate(days):
        for c, q in (mkt.get(d) or {}).items():
            j = ci[c]
            C[t, j] = float(q.get("close") or np.nan)
            A[t, j] = float(q.get("amount") or np.nan) * 1000.0
            P[t, j] = q.get("pct_chg")
            L[t, j] = float(q.get("low") or np.nan)

    # ★ 2026-12-05 统一口径：MA7 用 nanmean，同时记「前 7 日有效收盘个数」。
    #   旧实现要求 `seg` 全有值（.all()），停牌复牌股会算不出 MA7 ⇒ 与内核不一致；
    #   现在两边都按 `ma_valid >= config.MIN_MA_VALID` 判「可判定」。
    ma7 = np.full((n_d, n_c), np.nan)
    ma_cnt = np.zeros((n_d, n_c), dtype=int)
    for t in range(MA_WIN, n_d):
        _seg = C[t - MA_WIN:t]
        ma7[t] = _quiet_nanmean(_seg, axis=0)
        ma_cnt[t] = np.isfinite(_seg).sum(axis=0)
    vma5 = np.full((n_d, n_c), np.nan)
    for t in range(5, n_d):
        vma5[t] = _quiet_nanmean(A[t - 5:t], axis=0)

    # 大盘：上证 MA7 是「全体清仓」的总闸
    # ★ 2026-12-06（P0-3）：改为**本地优先**取指数；`--no-tushare` 现在表示
    #   「不许联网补缺口」，而不是「干脆拿不到大盘」——离线复盘也能跑。
    market_close = market_ma7 = None
    try:
        from engine.v7_index import load_sse
        _icl, _amt, _info = load_sse(days, allow_tushare=use_tushare)
        icl = np.array(_icl, dtype=float)
        ima7 = _ma7(icl)
        if np.isfinite(icl[i]):
            market_close = float(icl[i])
        if np.isfinite(ima7[i]):
            market_ma7 = float(ima7[i])
    except Exception as e:  # noqa: BLE001
        market_err = f"大盘指数不可用（{type(e).__name__}: {e}）"
    else:
        market_err = None

    market_ok = None
    if market_close is not None and market_ma7 is not None:
        market_ok = market_close >= market_ma7   # ★ 与内核一致：等于 MA7 视为站上

    # 板块序列：与 pick_v7 / topdown_v9 完全相同的构造（ETF 优先，无 ETF 退等权）
    from datahub.v7_pit import industry_for_signal, proxies_for_signal
    ind, industry_membership = industry_for_signal(target, static_file=IND,
                                                  directory=ROOT / "data/v7_membership/fine")
    etf, proxy_membership = proxies_for_signal(target, pickle.loads(ETF_PKL.read_bytes()),
                                               directory=ROOT / "data/v7_membership/proxies")
    sectors = defaultdict(list)
    for c in codes:
        s = ind.get(c)
        if s:
            sectors[s].append(c)
    day_i = {d: t for t, d in enumerate(days)}
    sec_ret, sec_above, sec_close = {}, {}, {}
    for s, cs in sectors.items():
        if len(cs) < 5:
            continue
        e = etf.get(s)
        if e:
            r = np.full(n_d, np.nan)
            cl = np.full(n_d, np.nan)
            am = np.full(n_d, np.nan)
            for k, d in enumerate(e["dates"]):
                t = day_i.get(d)
                if t is None:
                    continue
                cl[t] = e["close"][k]
                r[t] = e["pct"][k] / 100.0
                am[t] = e["amount"][k]
        else:
            js = [ci[c] for c in cs]
            # ★★ 2026-12-05（D7）：与 `topdown_v9.py` / `pick_v7.py` 同步修单位分叉 ——
            #   `P` 是 `pct_chg`（百分数），ETF 分支用 `pct/100`（小数），此前这里漏 /100
            #   ⇒ 无 ETF 板块的「板块单日跌 > 2.5%」被放大成「板块跌就卖」。
            r = np.nanmean(P[:, js], axis=1) / 100.0
            cl = np.cumprod(1 + np.nan_to_num(r))
            am = np.nansum(A[:, js], axis=1)
        sec_ret[s] = r
        sec_close[s] = cl
        # ★ 2026-12-06 审计（F7）：板块 MA 的「有效收盘」口径与个股统一（nanmean + 有效数 ≥ MIN_MA_VALID）。
        #   原先用 `seg.all()`；MA_WIN(7) == MIN_MA_VALID(7) 时两者等价，调小门槛后才会分叉。
        ma = np.full(n_d, np.nan)
        _ma_cnt = np.zeros(n_d, dtype=int)
        for t in range(MA_WIN, n_d):
            seg = cl[t - MA_WIN:t]
            ma[t] = np.nanmean(seg)
            _ma_cnt[t] = int(np.isfinite(seg).sum())
        sec_above[s] = (np.isfinite(cl) & np.isfinite(ma) & (cl > ma)
                        & (_ma_cnt >= int(getattr(V7, "MIN_MA_VALID", 7))))
        # ★ 2026-12-06 审计（D5）：此处原有一段 `vma` 计算 + `_ = vma` 占位 + 重复的
        #   `sec_ret[s] = r`，全部是死代码（放量判定在下面按持仓所属板块单独算）。
        #   留着只会让下一次改动把错误照抄一遍，已删。

    # 板块连续走弱计数（与回测 sec_weak 同义：连续不在 MA7 之上的天数）
    sec_weak = {k: np.zeros(n_d, dtype=int) for k in sec_above}
    for k in sec_above:
        for t in range(1, n_d):
            sec_weak[k][t] = (sec_weak[k][t - 1] + 1) if (not sec_above[k][t]) else 0
    # 板块放量下跌
    sec_dump = {}
    for k in sec_ret:
        amt = None
        e = etf.get(k)
        if e:
            amt = np.full(n_d, np.nan)
            for kk, d in enumerate(e["dates"]):
                t = day_i.get(d)
                if t is not None:
                    amt[t] = e["amount"][kk]
        else:
            js = [ci[c] for c in sectors[k]]
            amt = np.nansum(A[:, js], axis=1)
        vma = np.full(n_d, np.nan)
        for t in range(5, n_d):
            seg = amt[t - 5:t]
            if np.isfinite(seg).all():
                vma[t] = seg.mean()
        sec_dump[k] = (sec_ret[k] < 0) & np.isfinite(vma) & (amt > DUMP_VOL_MULT * vma)

    out_pos = []
    # ★ 2026-12-09（F1）：交易日历只取一次，供每笔持仓换算「预计卖出日」。
    _fwd, _cal_src = _upcoming_trading_days(target, 12, allow_tushare=use_tushare)
    for p in positions:
        code = p.get("code") or ""
        entry_date = str(p.get("entry_date") or "")
        if entry_date > target:
            continue
        sector = ind.get(code) or p.get("sector") or ""
        j = ci.get(code)
        rec = {
            "code": code, "name": p.get("name") or code, "sector": sector,
            "entry": p.get("entry"), "entry_date": entry_date,
            "shares": p.get("shares"),
            "close": None, "pct": None, "ma7": None,
            "stock_exit_ma_period": V7.STOCK_EXIT_MA, "stock_exit_ma": None,
            "pnl_pct": None, "action": "hold", "reasons": [], "t1_locked": entry_date == target,
            "exit_signal_date": None, "exit_rules": [], "pending_exit": False,
            # ★ S6：可成交性提示（不是卖点，不改变 action）
            "fill_hint": None,
            # ★ F1（2026-12-09）：卖点日历 —— 见 docs/V7_PLAYBOOK.md「持有满 N 日」口径
            "hold_days": None, "max_hold_days": None, "hold_days_left": None,
            "sell_signal_expected_date": None, "sell_date_expected": None,
            "sell_date_basis": None,
        }
        _seg_ma = [quote_price(mkt[dd].get(code)) for dd in days[max(0, i - V7.STOCK_EXIT_MA):i]]
        stock_ma = prior_stock_ma(_seg_ma, V7.STOCK_EXIT_MA)
        stock_ma_valid = int(sum(1 for v in _seg_ma if np.isfinite(v) and v > 0))
        rec["stock_exit_ma_valid"] = stock_ma_valid
        rec["stock_exit_ma"] = round(stock_ma, 3) if stock_ma is not None else None
        quoted = j is not None and np.isfinite(quote_price(mkt[target].get(code)))
        if quoted:
            rec["close"] = round(float(C[i, j]), 3)
            rec["pct"] = round(float(P[i, j]), 2) if np.isfinite(P[i, j]) else None
            rec["ma7"] = round(float(ma7[i, j]), 3) if np.isfinite(ma7[i, j]) else None
            # ★ S6：当日收盘是否跌停 —— 只影响「能不能按次日开盘成交」的披露。
            rec["fill_hint"] = _fill_hint(code, C[i, j], P[i, j], L[i, j])
            if p.get("entry"):
                try:
                    rec["pnl_pct"] = round((float(C[i, j]) / float(p["entry"]) - 1) * 100, 2)
                except (TypeError, ValueError) as e:
                    # 入场价缺失/非法时浮盈显示「—」，但要留痕，不能静默当成 0%
                    print(f"[持仓] {code} 入场价 {p.get('entry')!r} 非法（{type(e).__name__}），"
                          f"浮盈记为未知", file=sys.stderr)

        # ★ 2026-12-05：规则判定统一走 `engine.v7_exit.decide()`。
        #   本文件只负责把当日数据装成 ExitState —— 规则、优先级、情绪抑制都在公共函数里，
        #   与 check_sell_v7、回测内核同源。三处曾分叉的输入口径在此固定：
        #     · MA7 有效性：ma_valid >= MIN_MA_VALID（与内核一致）
        #     · 大盘比较符：>= （在 market_ok 计算处）
        #     · 情绪分：lag=SENT_LAG 的日频分（与内核一致）
        _sec_ret = None
        _sec_weak = 0
        _sec_dump = False
        if sector and sector in sec_ret:
            _sr = sec_ret[sector][i]
            _sec_ret = float(_sr) if np.isfinite(_sr) else None
            _sec_weak = int(sec_weak[sector][i]) if sector in sec_weak else 0
            _sec_dump = bool(sec_dump[sector][i]) if sector in sec_dump else False
        # ===== P01：趋势失守 / 持仓风控输入 =====
        _stock_closes = np.array([quote_price(mkt[d].get(code)) for d in days[:i + 1]], dtype=float)
        _stock_lost = bool(lost_bull(_stock_closes, getattr(V7, "EXIT_STOCK_TREND_MA", ())))
        _sec_lost = False
        _scl = sec_close.get(sector)
        if _scl is not None:
            _scl_seg = np.asarray(_scl[:i + 1], dtype=float)
            _sec_lost = bool(lost_bull(_scl_seg, getattr(V7, "EXIT_SECTOR_TREND_MA", ())))
        _entry_i = None
        try:
            _entry_i = days.index(entry_date) if entry_date in days else None
        except ValueError:
            _entry_i = None
        _peak_dd = None
        _hold_days = None
        if _entry_i is not None and 0 <= _entry_i <= i:
            _hold_days = int(i - _entry_i)
            _seg = _stock_closes[_entry_i:i + 1]
            _finite = _seg[np.isfinite(_seg) & (_seg > 0)]
            if len(_finite) and np.isfinite(_stock_closes[i]):
                _peak_dd = round((_stock_closes[i] / float(_finite.max()) - 1) * 100, 3)
        _st = ExitState(
            code=code, sector=sector,
            close=float(C[i, j]) if quoted else None, pct=(float(P[i, j]) if quoted and np.isfinite(P[i, j]) else None),
            ma7=(float(ma7[i, j]) if quoted and np.isfinite(ma7[i, j]) else None),
            ma_valid=int(ma_cnt[i, j]) if quoted else 0, entry=p.get("entry"),
            stock_exit_ma=stock_ma, stock_exit_ma_period=V7.STOCK_EXIT_MA,
            stock_exit_ma_valid=stock_ma_valid,
            amt=(float(A[i, j]) if quoted and np.isfinite(A[i, j]) else None),
            vma5=(float(vma5[i, j]) if quoted and np.isfinite(vma5[i, j]) else None),
            sec_ret=_sec_ret, sec_weak=_sec_weak, sec_dump=_sec_dump,
            market_ok=market_ok, market_close=market_close, market_ma7=market_ma7,
            sent_score=_sent_lag,
            # ★ 2026-12-06 审计修：此前 `rules.stop_loss` 会显示 EXEC_STOP_LOSS，
            #   但 ExitState 根本没传这个字段、decide() 也没有止损分支
            #   ⇒ 「显示有、实际永不触发」。现传入并由 decide() 统一判定。
            stop_loss_pct=float(getattr(V7, "EXEC_STOP_LOSS", 0.0) or 0.0),
            stock_trend_lost=_stock_lost, sector_trend_lost=_sec_lost,
            peak_drawdown_pct=_peak_dd, hold_days=_hold_days,
        )
        _res = decide(_st)
        rec["reasons"] = _res["reasons"]
        rec["rule"] = _res["rule"]
        rec["action"] = "sell" if _res["action"] == "sell" else "hold"
        if rec["action"] == "sell":
            rec.update(exit_signal_date=target, exit_rules=_res["exit_rules"], pending_exit=True)
        elif not quoted:
            rec.update(action="nodata", reasons=["当日无行情（停牌或代码不在缓存）"])

        # ===== F1（2026-12-09）把「持有满 N 日」摊成日历 =====
        # 口径与内核同源：买入日收盘 = 第 0 日；hold_days >= P01_MAX_HOLD_DAYS 当日收盘判定，
        # **次一交易日 09:30 开盘卖出** ⇒ 「持有满 3 日」的真实卖出日是买入后第 4 个交易日。
        rec.update(sell_calendar(_hold_days, getattr(V7, "P01_MAX_HOLD_DAYS", 0), _fwd,
                                 action=rec["action"]))
        if rec["action"] == "sell":
            rec["sell_signal_expected_date"] = target
        out_pos.append(rec)

    carry_pending_exits(out_pos, previous_exit, target)
    # 续挂的卖单（此前已触发、尚未成交）要按「尽快卖」重新标日历，不能沿用当时的持有天数
    for _r in out_pos:
        if _r.get("pending_exit") and _r.get("action") == "sell" and _r.get("exit_signal_date") != target:
            _r["sell_signal_expected_date"] = _r.get("exit_signal_date")
            _r["sell_date_expected"] = _fwd[0] if _fwd else None
            _r["sell_date_basis"] = (f"卖单自 {_r.get('exit_signal_date')} 起续挂、尚未成交 ⇒ "
                                     "下一个可成交开盘尽快卖出")
    return {
        "date": target,
        "generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "cache": cache.name,
        # ★ F1：日历来源必须随产物落盘 —— `weekday` 档未校正节假日，读到它就要降置信度
        "sell_calendar": {
            "source": _cal_src,
            "next_days": _fwd[:6],
            "note": ("tushare=官方交易日历" if _cal_src == "tushare"
                     else "weekday=工作日近似（**未校正节假日**，跨节假日的预计卖出日不可直接采信）"),
        },
        "window": {"start": days[0], "end": days[-1], "n_tdays": n_d},
        "industry_membership": industry_membership,
        "industry_proxy_mapping": proxy_membership,
        "market": {
            "ok": market_ok,
            "close": round(market_close, 2) if market_close else None,
            "ma7": round(market_ma7, 2) if market_ma7 else None,
            "error": market_err,
        },
        "sentiment": {"score": _sent_lag, "date": _sd, "lag": SENT_LAG,
                      "hold_max": SENT_HOLD_MAX, "hold_lock": bool(_hold_lock)},
        "rules": {
            "rule_profile": V7.RULE_PROFILE,
            "rule_freeze_date": V7.RULE_FREEZE_DATE,
            "rule_effective_date": V7.RULE_EFFECTIVE_DATE,
            "market_break_ma7": "上证收盘 < MA7 → 全部清仓",
            # ★ 2026-12-07 审查（B1）：若已把个股卖点均线改回 MA7，则这条**必然生效**
            #   （decide() 会强制恢复），不能再按 DISABLE_SELL_RULES 的字面值报告。
            "stock_break_ma7": (int(getattr(V7, "STOCK_EXIT_MA", 7)) == 7
                                or "stock_break" not in {r.strip() for r in V7.DISABLE_SELL_RULES.split(",")}),
            "stock_exit_ma_period": V7.STOCK_EXIT_MA,
            "stock_dump": f"跌 + 成交额 > {DUMP_VOL_MULT}× 前5日均额",
            "sector_weak_days": SEC_WEAK_DAYS,
            "sector_dump": f"板块跌 + 成交额 > {DUMP_VOL_MULT}× 前5日均额",
            "sector_drop_pct": SEC_DROP_PCT,
            "sent_hold": (f"> {SENT_HOLD_MAX} 暂缓卖出（lag={SENT_LAG}，不抑制大盘全清）"
                          if SENT_HOLD_MAX >= 0 else "关闭"),
            "stop_loss": V7.EXEC_STOP_LOSS or "不设",
            "trend_exit_stock": (f"个股失守 MA{getattr(V7, 'EXIT_STOCK_TREND_MA', ())} 多头"
                                 if getattr(V7, "EXIT_STOCK_TREND_MA", ()) else "关闭"),
            "trend_exit_sector": (f"板块失守 MA{getattr(V7, 'EXIT_SECTOR_TREND_MA', ())} 多头"
                                  if getattr(V7, "EXIT_SECTOR_TREND_MA", ()) else "关闭"),
            "trail_give_pct": getattr(V7, "P01_TRAIL_GIVE_PCT", 0) or "关闭",
            "max_hold_days": getattr(V7, "P01_MAX_HOLD_DAYS", 0) or "关闭",
            "t_plus_1": True,
        },
        "positions": out_pos,
        "n_sell": sum(1 for r in out_pos if r["action"] == "sell"),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="v7 持仓卖点判定（与回测同规则）")
    ap.add_argument("--date", default="", help="判定日 YYYYMMDD；默认最近已完成交易日")
    ap.add_argument("--positions", default=str(POS_FILE), help="持仓文件")
    ap.add_argument("--cache", default="", help="marketx 缓存路径")
    ap.add_argument("--no-tushare", action="store_true",
                    help="禁止联网补指数缺口（2026-12-06 P0-3 后语义：本地 sse_daily.pkl 优先，"
                         "此开关=不许补缺口；本地覆盖不足时大盘判定不可用，仅调试用）")
    ap.add_argument("--json", action="store_true", help="只输出 JSON")
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()

    # ★ 2026-12-07 审查（B3）：只在回测内核实现的研究开关，实盘必须拒绝（fail-closed）。
    _unimpl = V7.live_unimplemented_switches()
    if _unimpl:
        print(f"[参数] ✗ 以下研究开关只在回测内核实现、实盘未实现：{_unimpl} ⇒ 拒绝判定",
              file=sys.stderr)
        return 7

    pf = Path(a.positions)
    if not pf.exists():
        print(f"[持仓] ✗ 找不到 {pf}", file=sys.stderr)
        return 5
    pos = (json.loads(pf.read_text(encoding="utf-8")) or {}).get("positions") or []

    target = a.date or latest_completed_trading_day()
    if not target:
        print("[日期] ✗ 无法确定最近已完成交易日（tushare 不可用时可显式传 --date）", file=sys.stderr)
        return 3
    cache = Path(a.cache) if a.cache else _resolve_cache()

    live = (target >= V7.RULE_EFFECTIVE_DATE and not a.date and not a.cache and pf.resolve() == POS_FILE.resolve()
            and Path(a.out).resolve() == OUT.resolve())
    res = judge(target, pos, cache, use_tushare=not a.no_tushare,
                previous_exit=load_previous_exit(target) if live else None)
    if res.get("error"):
        print(f"[判定] ✗ {res['error']}", file=sys.stderr)
        return 2

    op = Path(a.out)
    if live:
        save_exit_result(res)
    else:
        if op.resolve() == OUT.resolve():
            op = OUT.parent / "exit_v7_replay" / f"{target}.json"
        _atomic_json(op, res)

    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0

    mk = res["market"]
    _mb_off = "market_break" in {r.strip() for r in V7.DISABLE_SELL_RULES.split(",")}
    gate = ("大盘 MA7 之上（可持有）" if mk["ok"] else
            ("大盘已跌破 MA7，但本档案已关闭「大盘破 MA7 全清」卖点（仅披露，不触发）"
             if _mb_off else "⚠ 大盘已跌破 MA7 → 按规则全部清仓") if mk["ok"] is False else
            f"大盘判定不可用（{mk['error']}）")
    print(f"【v7 卖点判定 · {res['date']}】{gate}")
    _sc = res.get("sell_calendar") or {}
    if _sc.get("source") and _sc.get("source") != "tushare":
        print(f"⚠ 交易日历来源={_sc['source']}：{_sc.get('note')}")
    _se = res.get("sentiment") or {}
    if _se.get("score") is not None:
        print(f"情绪温度分 {_se['score']}（{_se['date']}，lag={_se['lag']}）"
              + (f" > {_se['hold_max']} ⇒ **强势日暂缓卖出**（个股/板块卖点被抑制，大盘全清不受影响）"
                 if _se.get("hold_lock") else f" ≤ {_se['hold_max']} ⇒ 卖点正常执行"))
    else:
        print(f"情绪温度分缺失（{_se.get('date')}）⇒ 不做抑制，卖点照常执行")
    if mk["close"]:
        print(f"上证 {mk['close']} / MA7 {mk['ma7']}")
    if not res["positions"]:
        print("当前无持仓 → 无卖点")
    for p in res["positions"]:
        tag = {"sell": "★ 卖出", "hold": "继续持有", "nodata": "无行情"}.get(p["action"], p["action"])
        pnl = f"{p['pnl_pct']:+.2f}%" if p["pnl_pct"] is not None else "—"
        print(f"\n{p['name']}（{p['code']}｜{p['sector']}）→ {tag}｜浮盈 {pnl}"
              f"｜收 {p['close']} / MA{p['stock_exit_ma_period']} {p['stock_exit_ma']}")
        for r in p["reasons"]:
            print(f"   · {r}")
        if p.get("sell_date_expected"):
            _sd = str(p["sell_date_expected"])
            _sd = f"{_sd[:4]}-{_sd[4:6]}-{_sd[6:]}" if len(_sd) == 8 else _sd
            print(f"   📅 预计卖出日 {_sd} —— {p.get('sell_date_basis') or ''}")
        elif p.get("sell_date_basis"):
            print(f"   📅 {p['sell_date_basis']}")
        if p.get("fill_hint"):
            print(f"   ⚠ {p['fill_hint']}")
    if res["n_sell"]:
        print(f"\n合计 {res['n_sell']} 只触发卖点 → 次一交易日开盘执行卖出（T+1）")
    print(f"\n产物：{op}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
