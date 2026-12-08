#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v7 卖点检查（**盘中实时巡检入口**）：对模拟盘持仓逐一判定是否触发卖点。

★ 规则同源：与 `scripts/exit_v7.py`、`research/rebuild/topdown_v9.py` 是同一套 6 条卖点。
  两者的分工：
    - `exit_v7.py`  收盘后**权威判定**（判定日可指定、可复现），接进 `quant_v7.py run` 与每日推送
    - `check_sell_v7.py`  本脚本，**盘中实时巡检**（11:00 / 14:30），用实时价替换当日收盘做提前预警
  阈值由 config/v7.py 管理，两种入口复用同一套规则；盘中报价只供预警。

卖点（任一命中即卖，与回测逐条对应）：
  1. 大盘（上证）收盘 < MA7 → **全部清仓**（最高优先级）
  2. 个股收盘 < 此前 STOCK_EXIT_MA 个交易日的有效平均收盘（盘中用当日成交价预警）
  3. 个股放量下跌（跌 且 成交额 > EXIT_DUMP_VOL_MULT×前5日均额，现值 1.5）
  4. 所属板块连续走弱 >= 2 个交易日（连续不在板块 MA7 之上）
  5. 所属板块放量下跌（板块跌 且 板块成交额 > EXIT_DUMP_VOL_MULT×前5日均额，现值 1.5）
  6. 所属板块单日收益率（%）< config.EXIT_SEC_DROP_PCT
  7. （不使用固定止损；若 config 里 EXEC_STOP_LOSS>0 才检查）

T+1：当日新仓可以接受盘中预警；收盘权威判定后最快下一交易日成交。

★ 本脚本存在的理由正是「拖一天有代价」（2026-12-03 实测，`CHANGELOG` 第 96 条）：
  把回测卖价从「触发日收盘」换成「次日开盘」后逐笔比较，三类卖点的代价差得很远 ——
    大盘破 MA7（56 笔）    次日跳空 +0.15%   前视代价 ≈ 0（低开率 48%）
    板块卖点（35 笔）      次日跳空 −0.91%   代价 −0.91%/笔（低开率 63%）
    个股卖点（27 笔）      次日跳空 −0.24%   代价 −0.62%/笔（单笔主导，剔一字跌停后 −0.24%）
  ⇒ **盘中巡检的价值集中在规则 2~6（个股/板块类）**：它们触发时个股正在跌，早半天走能少亏。
  ⇒ 规则 1（大盘破 MA7）不必为抢价格盯盘（拖一天≈无差），但它**全部清仓**的优先级不变。
  ⚠ 一字跌停/封死时，任何卖点信号都**执行不了**（回测未建模，118 笔里 1 笔）。

输出：reports/sell_v7.json + 终端摘要
"""
from __future__ import annotations
import json, pickle, sys
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from config import v7 as V7
from engine.v7_exit import ExitState, decide, lost_bull, prior_stock_ma, quote_price
OUT = ROOT / "reports" / "sell_v7.json"
POS_FILE = ROOT / "data" / "live" / "v7_positions.json"

# 卖点阈值唯一源 = config/v7.py（与 exit_v7.py 读同一份，禁止在此另写数值）
DUMP_VOL_MULT = V7.EXIT_DUMP_VOL_MULT
SEC_WEAK_DAYS = V7.EXIT_SEC_WEAK_DAYS
SEC_DROP_PCT = V7.EXIT_SEC_DROP_PCT
MA_WIN = V7.EXIT_MA_WINDOW


def intraday_stock_state(history, live_quote, *, close_bar=None, fraction=1.0):
    """使用当日快照和此前交易日的日线，返回同价基的个股均线及成交额。"""
    q = close_bar or {}
    live_quote = live_quote or {}
    live_px = quote_price(live_quote, "price")
    if live_quote.get("vol") is not None and not (quote_price(live_quote, "vol") > 0):
        live_px = np.nan
    close = live_px if np.isfinite(live_px) else quote_price(q)
    pct, amt = (q.get("pct_chg"), q.get("amount")) if np.isfinite(close) else (None, None)
    closes = [quote_price(bar) for bar in history]
    if np.isfinite(live_px):
        pre = quote_price(live_quote, "pre_close")
        if np.isfinite(pre):
            pct = (close / pre - 1) * 100
            last_close = next((v for v in reversed(closes) if np.isfinite(v)), None)
            if last_close is not None:
                closes = [v * (pre / last_close) for v in closes]
        if live_quote.get("amount_wan") not in (None, "", "--"):
            amt = float(live_quote["amount_wan"]) * 10 / fraction  # 万元转千元
    return ExitState(close=close, pct=pct, amt=amt, ma7=prior_stock_ma(closes, MA_WIN),
                     ma_valid=int(sum(np.isfinite(v) for v in closes[-MA_WIN:])),
                     stock_exit_ma=prior_stock_ma(closes, V7.STOCK_EXIT_MA),
                     stock_exit_ma_period=V7.STOCK_EXIT_MA,
                     # ★ D1′：MA5 的有效收盘根数（停牌复牌股不能用 1 根算出一条 MA5）
                     stock_exit_ma_valid=int(sum(1 for v in closes[-V7.STOCK_EXIT_MA:]
                                                 if np.isfinite(v) and v > 0)),
                     vma5=prior_stock_ma([quote_price(bar, "amount") for bar in history], 5))


def stock_close_series(history, live_quote, close_bar=None):
    """历史日线收盘 + 当日价，**统一到 qfq 基准**，供「均线排列/峰值回撤」使用。

    ★ 2026-12-08 审计（C1）新增。为什么需要单独一条序列：
      `intraday_stock_state` 返回的是「与实时价同基」的均线值，但 P01 的
      `stock_lost_bull`（失守 MA5/10/20 多头）与 `trail_give`（峰值回撤）需要的是
      **整条收盘序列**，此前盘中路径压根没算 ⇒ 4 条 P01 卖点在盘中永远不触发。
    换算：实时价是原始价、缓存是前复权价 ⇒ `qfq_today = 实时价 × 最后有效收盘 / pre_close`。
    """
    closes = [quote_price(bar) for bar in history]
    last = next((v for v in reversed(closes) if np.isfinite(v) and v > 0), None)
    live_quote = live_quote or {}
    live_px = quote_price(live_quote, "price")
    pre = quote_price(live_quote, "pre_close")
    today = np.nan
    if np.isfinite(live_px) and last is not None and np.isfinite(pre) and pre > 0:
        today = live_px * (last / pre)
    elif np.isfinite(quote_price(close_bar or {})):
        today = quote_price(close_bar or {})
    return closes + [float(today)]


def sector_close_series(e, quote, day, *, allow_day_close=True):
    """板块收盘序列（**与 exit_v7 同口径**：按 pct 复利累乘，含当日）。

    exit_v7 的 `sec_close` 用 `cumprod(1 + pct/100)` 构造（ETF 与成员等权两条分支都是），
    这里必须用同一构造，否则「板块失守 5/20/60 多头」在盘中与收盘会得出不同结论
    （ETF 分红除息日原始价会跳水，复利序列不会）。
    """
    if not e:
        return []
    dates, pct = e.get("dates") or [], e.get("pct")
    if pct is None:
        return []
    prior_n = sum(str(d) < day for d in dates)
    rets: list[float] = []
    for k in range(min(prior_n, len(pct))):
        try:
            v = float(pct[k])
        except (TypeError, ValueError):
            v = float("nan")
        rets.append(v / 100.0 if np.isfinite(v) else 0.0)
    q = quote or {}
    px, pre = quote_price(q, "price"), quote_price(q, "pre_close")
    today_ret = None
    if np.isfinite(px) and np.isfinite(pre) and pre > 0:
        today_ret = px / pre - 1
    elif (allow_day_close and prior_n < len(dates) and str(dates[prior_n]) == day
          and prior_n < len(pct)):
        try:
            v = float(pct[prior_n])
        except (TypeError, ValueError):
            v = float("nan")
        today_ret = v / 100.0 if np.isfinite(v) else 0.0
    if today_ret is not None:
        rets.append(today_ret)
    if not rets:
        return []
    return [float(x) for x in np.cumprod(1.0 + np.asarray(rets, dtype=float))]


def intraday_sector_inputs(e, quote, day, *, fraction=1.0, allow_day_close=True):
    """行业 MA7、走弱天数与放量跌，当前交易日最多计一根。

    ★ 2026-12-08 审计（D3′）：MA7 / 走弱天数**必须**用「pct 复利序列」（`sector_close_series`），
    不能再用 ETF 原始收盘 —— ETF 分红除息日原始价会跳水，拿它算 MA7 会把「板块刚跌破 MA7」
    误判成「板块转弱」，与 `exit_v7` 的 `cumprod(1 + pct/100)` 口径分叉。
    原始收盘只保留给「当日涨跌 / 成交额」用。
    """
    if not e:
        return None, 0, False
    dates = e["dates"]
    prior_n = sum(str(date) < day for date in dates)
    raw = list(map(float, e["close"][:prior_n]))
    amounts = e.get("amount")
    amounts = list(amounts) if amounts is not None else []
    quote = quote or {}
    px = quote_price(quote, "price")
    pre = quote_price(quote, "pre_close")
    amount = None
    if np.isfinite(px) and np.isfinite(pre) and raw and raw[-1] > 0:
        ret = px / pre - 1
        if quote.get("amount_wan") not in (None, "", "--"):
            amount = float(quote["amount_wan"]) * 10 / fraction
    elif allow_day_close and prior_n < len(dates) and str(dates[prior_n]) == day:
        ret = float(e["pct"][prior_n]) / 100
        amount = amounts[prior_n] if prior_n < len(amounts) else None
    else:
        return None, 0, False

    closes = sector_close_series(e, quote, day, allow_day_close=allow_day_close)
    if not closes:
        return None, 0, False

    weak_days = 0
    if len(closes) >= MA_WIN + SEC_WEAK_DAYS:
        for end in range(len(closes), len(closes) - SEC_WEAK_DAYS, -1):
            previous = closes[end - MA_WIN - 1:end - 1]
            if closes[end - 1] > np.mean(previous):
                break
            weak_days += 1
    avg_amount = prior_stock_ma(amounts[:prior_n], 5)
    dump = ret < 0 and amount is not None and avg_amount is not None and amount > DUMP_VOL_MULT * avg_amount
    return ret, weak_days, dump


def main() -> int:
    # ★ 2026-12-07 审查（B3）：内核专有研究开关不得让盘中路径静默分叉。
    _unimpl = V7.live_unimplemented_switches()
    if _unimpl:
        print(f"[参数] ✗ 以下研究开关只在回测内核实现、实盘未实现：{_unimpl} ⇒ 拒绝巡检",
              file=sys.stderr)
        return 7
    if not POS_FILE.exists():
        print("当前无持仓（data/live/v7_positions.json 不存在）")
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps({"date": None, "sells": []}, ensure_ascii=False, indent=1), encoding="utf-8")
        return 0
    pos = json.loads(POS_FILE.read_text(encoding="utf-8")).get("positions", [])
    if not pos:
        print("当前无持仓")
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps({"date": None, "sells": []}), encoding="utf8")
        return 0
    # ★ 2026-12-06 审计（A3）：行情源与生产链路对齐 —— **优先 `marketx_live.pkl`**。
    #   原实现取 `marketx_20220104_*.pkl` 里文件名最大的一份，而 `quant_v7.refresh_marketx`
    #   **只写 live、不生成日快照** ⇒ 只要生产跑过一天，这里就会比选股/收盘卖点**落后 1 个以上交易日**，
    #   且没有任何提示（`d = days[-1]` 静默变成旧日期，实时价却按今天取）。现改为 live 优先，
    #   并把「用的是哪份缓存、数据日是哪天」写进产物，便于发现落后。
    _cands = sorted((ROOT / "data" / "backtest" / "cache").glob("marketx_20220104_*.pkl"))
    _live_cache = ROOT / "data" / "backtest" / "cache" / "marketx_live.pkl"
    _cache = _live_cache if _live_cache.exists() else (_cands[-1] if _cands else None)
    if _cache is None:
        print("[数据] ✗ 无 marketx 缓存（live 与日快照都不存在）", file=sys.stderr)
        return 3
    if _cache is not _live_cache:
        print(f"[数据] ⚠ 用日快照 {_cache.name}（{_live_cache.name} 不存在）——可能落后于生产链路",
              file=sys.stderr)
    mkt = {str(k): v for k, v in pickle.loads(_cache.read_bytes()).items()}
    days = sorted(mkt)
    i = len(days) - 1
    d = days[-1]
    ind = pickle.loads((ROOT / "research" / "selection_lab" / "industry_map.pkl").read_bytes())
    etf = pickle.loads((ROOT / "data" / "etf" / "industry_etf.pkl").read_bytes())

    # ★ 先把实时行情取回来：大盘判定必须用实时价，不能用昨收
    try:
        from datahub.realtime import fetch_quotes
        _codes = [p["code"] for p in pos] + ["000001.SH"] + [v["code"] for v in etf.values() if v.get("code")]
        _q, _ = fetch_quotes(_codes)
        wall_day = __import__("datetime").datetime.now().strftime("%Y%m%d")
        _q = {code: q for code, q in _q.items() if str(q.get("quote_ts") or "")[:8] == wall_day}
        _live_ok = bool(_q)
    except Exception as _e:  # noqa: BLE001
        print(f"[warn] 实时行情获取失败：{_e}", file=sys.stderr)
        _q, _live_ok = {}, False
    _judge_day = wall_day if _live_ok else d
    prior_days = [day for day in days if day < _judge_day]
    # 大盘：MA7 只取「今天之前」的 7 个收盘；价格优先用实时价（盘中）
    # ★ 2026-12-06 审计（A4）：原先这里**直接调 Tushare 的指数日线接口且不在 try 内**
    #   ⇒ 断网/无权限时脚本在取数处抛异常退出（连「卖出提示」都发不出去），且与
    #   P0-3「指数统一走 engine.v7_index、本地优先」的承诺不一致（这是第 4 个直调点）。
    #   现改为 `load_sse()`：本地 sse_daily.pkl 优先、缺口才补、来源写进输出。
    from engine.v7_index import load_sse
    try:
        _icl, _iamt, _idx_info = load_sse(days)
        _closes = [float(x) for x in _icl]
        # 行情日为界。当天盘中基线包含昨日收盘，收盘后基线从当天之前取。
        _prior = [c for t_, c in zip(days, _closes) if t_ < _judge_day]
        index_average = prior_stock_ma(_prior, MA_WIN)
        mkt_ma7 = index_average if index_average is not None else np.nan
        _idx_px = float(_closes[i]) if d == _judge_day and np.isfinite(_closes[i]) else np.nan
        _idx_err = None
    except Exception as _e:  # noqa: BLE001
        mkt_ma7, _idx_px = np.nan, np.nan
        _idx_info, _idx_err = {}, f"{type(_e).__name__}: {_e}"
        print(f"[warn] 上证指数不可用：{_idx_err} ⇒ 大盘判定跳过（不清仓）", file=sys.stderr)
    _live_idx = quote_price(_q.get("000001.SH"), "price")
    if np.isfinite(_live_idx):
        _idx_px = _live_idx
    market_bad = bool(np.isfinite(mkt_ma7) and np.isfinite(_idx_px) and _idx_px < mkt_ma7)
    if np.isfinite(mkt_ma7) and np.isfinite(_idx_px):
        print(f"[大盘] 上证 {_idx_px:.2f} vs MA7 {mkt_ma7:.2f} ⇒ "
              + ("低于均线，待收盘确认" if market_bad else "站上，正常"), file=sys.stderr)
    else:
        print(f"[大盘] ⚠ 不可判定（指数或实时价缺失）⇒ 不清仓、其余卖点照常", file=sys.stderr)


    # ★ 2026-12-03 情绪闸门：情绪 > SENT_HOLD_MAX 时**不卖**（强势日不因卖点下车）
    _SENT_SERIES = {}
    try:
        _sp = ROOT / "data" / "sentiment" / "series.pkl"
        if _sp.exists():
            _SENT_SERIES = pickle.loads(_sp.read_bytes())
    except Exception:  # noqa: BLE001
        _SENT_SERIES = {}
    _sent_now = None
    _sent_src = ""
    try:
        _ip = ROOT / "reports" / "sentiment_intraday.json"
        if _live_ok and _ip.exists():
            _ij = json.loads(_ip.read_text(encoding="utf-8"))
            _age = (__import__("datetime").datetime.now()
                    - __import__("datetime").datetime.strptime(_ij["ts"], "%Y-%m-%d %H:%M:%S")).total_seconds()
            _is_live = (_ij.get("session") == "盘中")
            if _is_live and _ij.get("date") == __import__("datetime").datetime.now().strftime("%Y%m%d") and _age <= 1800:
                _sent_now = int(_ij["score"]); _sent_src = "盘中实时"
            elif _ij.get("session") != "盘中":
                print(f"[提示] 情绪快照行情时间 {_ij.get('quote_ts')}（收盘后），改用日频分", file=sys.stderr)
    except Exception as _e:  # noqa: BLE001
        print(f"[warn] 盘中情绪读取失败：{_e}", file=sys.stderr)
    if _sent_now is None:
        # 回退：前一交易日收盘分（PIT，无前视）
        _today_key = __import__("datetime").datetime.now().strftime("%Y%m%d") if _live_ok else d
        if _SENT_SERIES.get(str(_today_key)) is not None:
            _sent_now = _SENT_SERIES[str(_today_key)]; _sent_src = "当日收盘分"
        else:
            _prev = days[i - 1] if i >= 1 else None
            if _prev is not None:
                _sent_now = _SENT_SERIES.get(str(_prev)); _sent_src = "前一日收盘"
    # ★ 2026-12-05 统一：抑制判定用**滞后 1 个交易日**的分（与 exit_v7 / 回测一致）。
    #   盘中实时分只作展示，不再改变规则结论 —— 否则同一天两条路径可能一个说卖一个说持有。
    lag = int(V7.SENT_LAG)
    sentiment_day = _judge_day if lag == 0 else (prior_days[-lag] if len(prior_days) >= lag else None)
    _sent_lag_score = _SENT_SERIES.get(sentiment_day)
    _hold_lock = (_sent_lag_score is not None
                  and V7.SENT_HOLD_MAX >= 0
                  and int(_sent_lag_score) > int(V7.SENT_HOLD_MAX))
    if _hold_lock:
        print(f"[情绪] 滞后分 {_sent_lag_score}（盘中实时 {_sent_now}/{_sent_src}）> {V7.SENT_HOLD_MAX}，"
              "大盘站上 MA7 时暂缓常规卖点")
    sells = []
    from scripts.exit_v7 import load_previous_exit
    previous = load_previous_exit(_judge_day) or {}
    pending = {(r["code"], str(r["entry_date"])): r for r in previous.get("positions", [])
               if r.get("action") == "sell" and r.get("code") and r.get("entry_date")}
    _dayset = set(days)
    _day_i = {day: k for k, day in enumerate(days)}
    # 排列判定需要的最长窗口（个股 5/10/20、板块 5/20/60 ⇒ 至少 61 根）
    _look = max(MA_WIN, V7.STOCK_EXIT_MA, 5,
                *(getattr(V7, "EXIT_STOCK_TREND_MA", ()) or (0,)),
                *((getattr(V7, "EXIT_SECTOR_TREND_MA", ()) or (0,)))) + 2
    for p in pos:
        entry_date = str(p.get("entry_date") or "")
        if entry_date > _judge_day:
            continue
        c = p["code"]
        previous_sale = pending.get((c, entry_date))
        if previous_sale:
            sells.append({**previous_sale, "pending_exit": True, "t1_locked": False})
            continue
        refs = prior_days[-_look:]
        history = [(mkt.get(day) or {}).get(c) or {} for day in refs]
        _st = intraday_stock_state(history, _q.get(c), close_bar=(mkt.get(_judge_day) or {}).get(c))
        C, stock_ma = _st.close, _st.stock_exit_ma
        entry = float(p.get("entry") or 0)
        s = ind.get(c) or p.get("sector") or ""
        e = etf.get(s) or {}
        _st.sec_ret, _st.sec_weak, _st.sec_dump = intraday_sector_inputs(e, _q.get(e.get("code")), _judge_day)
        # ===== P01：趋势失守 / 持仓风控（2026-12-08 审计 C1 补齐）=====
        #   此前只装「6 条旧卖点」的输入，P01 的 4 条（个股失守 5/10/20 多头、
        #   板块失守 5/20/60 多头、峰值回撤 5%、持有满 3 日）字段全部缺省 False/None
        #   ⇒ 盘中巡检永远不提示它们，而收盘 exit_v7 会卖 ⇒ 同一天两条路径结论相反。
        #   其中「持有满 3 日」在 156 笔基准里触发 73 次，是最常命中的一条。
        _scl = sector_close_series(e, _q.get(e.get("code")), _judge_day)
        _st.sector_trend_lost = bool(lost_bull(_scl, getattr(V7, "EXIT_SECTOR_TREND_MA", ()))) if _scl else False
        _closes_today = stock_close_series(history, _q.get(c), (mkt.get(_judge_day) or {}).get(c))
        _st.stock_trend_lost = bool(lost_bull(_closes_today, getattr(V7, "EXIT_STOCK_TREND_MA", ())))
        _hold_days, _peak_dd = None, None
        if entry_date and entry_date in _dayset:
            _ei = _day_i[entry_date]
            # 买入日收盘 = 第 0 天；当日若还没有日线（盘中）按「多一个交易日」计。
            _hold_days = sum(1 for _d in days if entry_date < _d <= _judge_day)
            if _judge_day not in _dayset:
                _hold_days += 1
            _seg = [quote_price((mkt.get(_d) or {}).get(c)) for _d in days[_ei:]]
            _seg.append(_closes_today[-1])
            _fin = [v for v in _seg if np.isfinite(v) and v > 0]
            if _fin and np.isfinite(_seg[-1]):
                _peak_dd = round((_seg[-1] / max(_fin) - 1) * 100, 3)
        _st.hold_days, _st.peak_drawdown_pct = _hold_days, _peak_dd
        _mkt_ok = (None if not (np.isfinite(mkt_ma7) and np.isfinite(_idx_px))
                   else (not market_bad))
        _st.code, _st.sector, _st.entry = c, s, entry or None
        _st.market_ok, _st.market_close, _st.market_ma7 = _mkt_ok, _idx_px, mkt_ma7
        _st.sent_score = _sent_lag_score
        _st.stop_loss_pct = V7.EXEC_STOP_LOSS
        _res = decide(_st)
        reasons = list(_res["reasons"])
        if _res["action"] == "hold" and _res["suppressed"]:
            print(f"[暂缓] {p.get('name', c)} 触发卖点（{'、'.join(_res['suppressed'])}），"
                  f"但情绪高位 → 今日不卖")
        # ★★ 2026-12-06 审计（A2）修：原判据是 `if reasons:` —— 而「情绪抑制」返回的
        #   action=hold、rule=sentiment_hold 同样带 2 条 reasons（「暂缓卖出」+「本会触发」），
        #   ⇒ 被抑制的持仓会被写进 `sell_v7.json` 的 `sells[]` 并在终端打印成「卖出 XXX」。
        #   下游（`sector_hourly` 推送、飞书盘中提示）读的就是这个数组 ⇒ **把「不卖」报成「卖」**。
        #   判据改为只认 action=="sell"；被抑制的情况已在上面单独打印，信息不丢。
        if _res["action"] == "sell":
            sells.append({"code": c, "name": p.get("name", c), "close": C if np.isfinite(C) else None,
                          "entry": entry, "pnl_pct": round((C/entry - 1)*100, 2) if entry and np.isfinite(C) else None,
                          "stock_exit_ma_period": V7.STOCK_EXIT_MA, "stock_exit_ma": stock_ma,
                          "exit_rules": _res["exit_rules"],
                          "entry_date": entry_date, "t1_locked": entry_date == _judge_day,
                          "pending_exit": False, "rule": _res["rule"], "reasons": reasons})
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"date": _judge_day, "data_date": d, "mode": "intraday_preview", "cache": _cache.name,
                               "rule_profile": V7.RULE_PROFILE, "rule_effective_date": V7.RULE_EFFECTIVE_DATE,
                               "index_source": (_idx_info or {}).get("source"),
                               "market_bad": bool(market_bad), "sells": sells},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"=== v7 卖点检查 · 数据日 {d}（{_cache.name}） · 实时 "
          f"{__import__('datetime').datetime.now().strftime('%H:%M')} ===")
    if market_bad:
        # ★ 2026-12-08 审计（C2）：P01 关闭了「大盘破 MA7 全清」⇒ 原提示
        #   「收盘后确认市场卖点」会让人一直等一个**不存在**的卖点。按档案分支输出。
        if "market_break" in {r.strip() for r in str(V7.DISABLE_SELL_RULES).split(",")}:
            print("盘中指数低于 MA7（本档案已关闭「大盘破位全清」，仅作披露，不产生卖点）")
        else:
            print("盘中指数低于 MA7，收盘后确认市场卖点")
    if not sells:
        print(f"持仓 {len(pos)} 只，本次无新增卖点预警")
    for s in sells:
        label = "既有待卖，核对成交回报" if s["pending_exit"] else "盘中卖出预警，待收盘确认"
        print(f"{label} {s.get('name') or s['code']}（{s['code']}），{'/'.join(s.get('reasons') or [])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
