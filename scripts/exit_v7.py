#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v7 持仓卖点判定（实盘执行端）。

背景
----
2026-12-01 之前，v7 链路**只有买入没有卖出**：`pick_v7.py` 每个交易日输出候选，
但 `data/live/v7_positions.json` 里的持仓从来没有任何脚本去判定「该不该卖」。
`topdown_v9.py` 回测里那 6 条卖点只活在回测里 ⇒ 回测的收益（现行基准 107 笔 / 毛 +1047.82% / 净 +672.76%，见 docs/STATUS.md；旧口径已作废）
建立在「一定会按规则卖出」的假设上，实盘却把这个假设交给了人的记性。

本脚本把回测的卖出判定原样搬到实盘，规则、阈值、优先级、T+1 约束全部一致。
阈值不写死在本地：从 `config/v7.py` 的 `EXIT_*` 读（与 `check_sell_v7.py` 同一源）。

卖出规则（与 `research/rebuild/topdown_v9.py:383-435` 逐条对应）
--------------------------------------------------------------
1. 大盘（上证 000001.SH）收盘 < MA7 ⇒ **全部清仓**（最高优先级，直接 short-circuit）
2. 个股收盘 < 个股 MA7
3. 个股放量下跌：当日跌幅 < 0 且 成交额 > EXIT_DUMP_VOL_MULT × 前 5 日均额（现值 1.5）
4. 所属板块连续走弱 ≥ 2 个交易日（连续不在板块 MA7 之上）
5. 所属板块放量下跌：板块当日下跌 且 板块成交额 > EXIT_DUMP_VOL_MULT × 前 5 日均额（现值 1.5）
6. 所属板块当日跌幅 < −2.5%

7. ★ 情绪抑制（2026-12-04 补，此前只有盘中 `check_sell_v7.py` 有）：
   滞后 `SENT_LAG`(=1) 个交易日的温度分 > `SENT_HOLD_MAX`(=95，D10) ⇒ **暂缓卖出**
   （规则 2~6 被抑制，reason 里回显「本会触发」；**规则 1 大盘全清不受影响**）。
   对应回测 `topdown_v9.py` 的 `if a.sent_hold >= 0 and _SENT[_sd] > a.sent_hold:
   bad_stock = False; bad_sec = False`。缺情绪序列时**不抑制**（宁可卖，不赌）。

T+1：买入当日不判定卖出（回测 `if p.get("date") == d: continue`）。
灾难止损：由 `engine.v7_exit.decide()` 统一判定，阈值取 `config.EXEC_STOP_LOSS`（默认 0=关闭）。
  ★ 2026-12-06 审计修：此前本脚本**不传** `stop_loss_pct`、`decide()` 也没有止损分支
  ⇒ 「设了 EXEC_STOP_LOSS>0 只有盘中 `check_sell_v7` 会止损，收盘权威路径永不止损」。
  现三处同源，且止损**不被情绪抑制**（灾难保护优先于「强势日不下车」）。
  ⚠ 但 10%/12% 经实测为负（`docs/AUDIT_BUYSELL_20261206.md` §3），默认仍为 0。

★ 执行时点：**这 6 条规则的「拖一天代价」差得非常远**（2026-12-03 实测，`CHANGELOG` 第 96 条）
------------------------------------------------------------------------------
回测卖价用的是「触发当日收盘」，属同 bar 前视。把成交价换成**次日开盘**后逐笔比较：

    卖点类型              笔数   触发日个股涨幅   次日跳空    前视代价
    1 大盘破 MA7           56      −0.15%        +0.15%     ≈ 0（低开率 48%，等于抛硬币）
    4/5/6 板块卖点         35      −0.76%        −0.91%     **−0.91%/笔**（低开率 63%）
    2/3 个股卖点           27      −2.14%        −0.24%※    −0.62%/笔（※单笔主导）

⇒ **原因不是「哪个卖点有前视」，而是「触发那天个股有没有在跌」**：大盘破位时跌的是指数、
  个股几乎没动（当日 −0.15%），晚一天卖不吃亏；个股/板块卖点触发时个股正在跌，
  等收盘才判定 = 让股价先跌了一整天，次日开盘还在继续低开。

⇒ **实盘执行含义**：规则 2/3/4/5/6（个股与板块类）触发当日就该走，**不要拖到次日开盘**；
  规则 1（大盘破 MA7）晚一天基本没差，不必为它专门盯盘。
  ⚠ 但规则 1 是**全部清仓**的最高优先级信号，「没差」指成交价、不指要不要执行。

⚠ 已知偏差：回测**未建模**「一字板/跌停封死卖不出」。历史口径里出现过 1 笔（000722.SZ 2022-06-01），
  该笔已不在现行 107 笔样本内，但风险本身仍在。
  本脚本只输出信号，实际能否成交取决于盘口 —— 一字跌停时该信号**执行不了**，不是脚本能解决的。
★ S6（2026-12-06）：为把这条风险「说出来」，每只持仓新增 `fill_hint` 字段：
  当日**收盘跌停**（跌幅接近该板限制且收盘=最低价）时标注「次日开盘可能无法成交」。
  它**不改变** action，只影响推送/人工执行时的预期管理。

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
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))

CACHE_GLOB = "marketx_20220104_*.pkl"
LIVE_CACHE = ROOT / "data" / "backtest" / "cache" / "marketx_live.pkl"
IND = ROOT / "research" / "selection_lab" / "industry_map.pkl"
ETF_PKL = ROOT / "data" / "etf" / "industry_etf.pkl"
POS_FILE = ROOT / "data" / "live" / "v7_positions.json"
OUT = ROOT / "reports" / "exit_v7.json"

# 卖出阈值 —— 唯一源在 config/v7.py（回测 topdown_v9.py 里是硬编码常数，改前两者对齐）
from config import v7 as _V7
# ★ 2026-12-05：卖点规则收进 `engine.v7_exit.decide()`（唯一实现）。
#   本文件只负责「准备数据 → 调 decide → 拼输出」，不再自己写规则，
#   避免与 check_sell_v7 / 回测内核再次分叉（2026-12-04 已因分叉出过三次事故）。
from engine.v7_exit import ExitState, decide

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
        if np.isfinite(seg).all():
            out[i] = seg.mean()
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


def judge(target: str, positions: list[dict], cache: Path, use_tushare: bool = True) -> dict:
    from config import v7 as V7

    mkt = {str(k): v for k, v in pickle.loads(cache.read_bytes()).items()}
    all_days = sorted(d for d in mkt if d <= target)
    # 窗口与 pick_v7 同一口径，避免「选股用近一年、卖点用近四月」这种新的错配
    _need = V7.START_TDAYS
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
            P[t, j] = float(q.get("pct_chg") or np.nan)
            L[t, j] = float(q.get("low") or np.nan)

    # ★ 2026-12-05 统一口径：MA7 用 nanmean，同时记「前 7 日有效收盘个数」。
    #   旧实现要求 `seg` 全有值（.all()），停牌复牌股会算不出 MA7 ⇒ 与内核不一致；
    #   现在两边都按 `ma_valid >= config.MIN_MA_VALID` 判「可判定」。
    ma7 = np.full((n_d, n_c), np.nan)
    ma_cnt = np.zeros((n_d, n_c), dtype=int)
    for t in range(MA_WIN, n_d):
        _seg = C[t - MA_WIN:t]
        ma7[t] = np.nanmean(_seg, axis=0)
        ma_cnt[t] = np.isfinite(_seg).sum(axis=0)
    vma5 = np.full((n_d, n_c), np.nan)
    for t in range(5, n_d):
        vma5[t] = np.nanmean(A[t - 5:t], axis=0)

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
    ind = pickle.loads(IND.read_bytes())
    etf = pickle.loads(ETF_PKL.read_bytes())
    sectors = defaultdict(list)
    for c in codes:
        s = ind.get(c)
        if s:
            sectors[s].append(c)
    day_i = {d: t for t, d in enumerate(days)}
    sec_ret, sec_above = {}, {}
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
    for p in positions:
        code = p.get("code") or ""
        entry_date = str(p.get("entry_date") or "")
        sector = p.get("sector") or ind.get(code) or ""
        j = ci.get(code)
        rec = {
            "code": code, "name": p.get("name") or code, "sector": sector,
            "entry": p.get("entry"), "entry_date": entry_date,
            "shares": p.get("shares"),
            "close": None, "pct": None, "ma7": None,
            "pnl_pct": None, "action": "hold", "reasons": [], "t1_locked": False,
            # ★ S6：可成交性提示（不是卖点，不改变 action）
            "fill_hint": None,
        }
        if j is None or not np.isfinite(C[i, j]):
            rec["reasons"] = ["当日无行情（停牌或代码不在缓存）"]
            rec["action"] = "nodata"
            out_pos.append(rec)
            continue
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

        # T+1：买入当日不可卖（回测同一约束）
        if entry_date == target:
            rec["t1_locked"] = True
            rec["reasons"] = ["买入当日 T+1 锁定，不可卖出（次日开始判定）"]
            out_pos.append(rec)
            continue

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
        _st = ExitState(
            code=code, sector=sector,
            close=float(C[i, j]), pct=(float(P[i, j]) if np.isfinite(P[i, j]) else None),
            ma7=(float(ma7[i, j]) if np.isfinite(ma7[i, j]) else None),
            ma_valid=int(ma_cnt[i, j]), entry=p.get("entry"),
            amt=(float(A[i, j]) if np.isfinite(A[i, j]) else None),
            vma5=(float(vma5[i, j]) if np.isfinite(vma5[i, j]) else None),
            sec_ret=_sec_ret, sec_weak=_sec_weak, sec_dump=_sec_dump,
            market_ok=market_ok, market_close=market_close, market_ma7=market_ma7,
            sent_score=_sent_lag,
            # ★ 2026-12-06 审计修：此前 `rules.stop_loss` 会显示 EXEC_STOP_LOSS，
            #   但 ExitState 根本没传这个字段、decide() 也没有止损分支
            #   ⇒ 「显示有、实际永不触发」。现传入并由 decide() 统一判定。
            stop_loss_pct=float(getattr(V7, "EXEC_STOP_LOSS", 0.0) or 0.0),
        )
        _res = decide(_st)
        rec["reasons"] = _res["reasons"]
        rec["rule"] = _res["rule"]
        rec["action"] = "sell" if _res["action"] == "sell" else "hold"
        out_pos.append(rec)

    return {
        "date": target,
        "generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "cache": cache.name,
        "window": {"start": days[0], "end": days[-1], "n_tdays": n_d},
        "market": {
            "ok": market_ok,
            "close": round(market_close, 2) if market_close else None,
            "ma7": round(market_ma7, 2) if market_ma7 else None,
            "error": market_err,
        },
        "sentiment": {"score": _sent_lag, "date": _sd, "lag": SENT_LAG,
                      "hold_max": SENT_HOLD_MAX, "hold_lock": bool(_hold_lock)},
        "rules": {
            "market_break_ma7": "上证收盘 < MA7 → 全部清仓",
            "stock_break_ma7": True,
            "stock_dump": f"跌 + 成交额 > {DUMP_VOL_MULT}× 前5日均额",
            "sector_weak_days": SEC_WEAK_DAYS,
            "sector_dump": f"板块跌 + 成交额 > {DUMP_VOL_MULT}× 前5日均额",
            "sector_drop_pct": SEC_DROP_PCT,
            "sent_hold": (f"> {SENT_HOLD_MAX} 暂缓卖出（lag={SENT_LAG}，不抑制大盘全清）"
                          if SENT_HOLD_MAX >= 0 else "关闭"),
            "stop_loss": V7.EXEC_STOP_LOSS or "不设",
            "time_stop": "无（用户 2026-12-01 定）",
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

    res = judge(target, pos, cache, use_tushare=not a.no_tushare)
    if res.get("error"):
        print(f"[判定] ✗ {res['error']}", file=sys.stderr)
        return 2

    op = Path(a.out)
    op.parent.mkdir(parents=True, exist_ok=True)
    op.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")

    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0

    mk = res["market"]
    gate = ("大盘 MA7 之上（可持有）" if mk["ok"] else
            "⚠ 大盘已跌破 MA7 → 按规则全部清仓" if mk["ok"] is False else
            f"大盘判定不可用（{mk['error']}）")
    print(f"【v7 卖点判定 · {res['date']}】{gate}")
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
              f"｜收 {p['close']} / MA7 {p['ma7']}")
        for r in p["reasons"]:
            print(f"   · {r}")
        if p.get("fill_hint"):
            print(f"   ⚠ {p['fill_hint']}")
    if res["n_sell"]:
        print(f"\n合计 {res['n_sell']} 只触发卖点 → 次一交易日开盘执行卖出（T+1）")
    print(f"\n产物：{op}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
