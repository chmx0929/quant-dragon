#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v7 卖点检查（**盘中实时巡检入口**）：对模拟盘持仓逐一判定是否触发卖点。

★ 规则同源：与 `scripts/exit_v7.py`、`research/rebuild/topdown_v9.py` 是同一套 6 条卖点。
  两者的分工：
    - `exit_v7.py`  收盘后**权威判定**（判定日可指定、可复现），接进 `quant_v7.py run` 与每日推送
    - `check_sell_v7.py`  本脚本，**盘中实时巡检**（11:00 / 14:30），用实时价替换当日收盘做提前预警
  ⇒ 改任何一条规则的阈值，**两个脚本必须同时改**；`selftest.py` 有交叉校验锁死。

卖点（任一命中即卖，与回测逐条对应）：
  1. 大盘（上证）收盘 < MA7 → **全部清仓**（最高优先级）
  2. 个股收盘 < 个股 MA7
  3. 个股放量下跌（跌 且 成交额 > EXIT_DUMP_VOL_MULT×前5日均额，现值 1.5）
  4. 所属板块连续走弱 >= 2 个交易日（连续不在板块 MA7 之上）
  5. 所属板块放量下跌（板块跌 且 板块成交额 > EXIT_DUMP_VOL_MULT×前5日均额，现值 1.5）
  6. 所属板块单日跌幅 < -2.5%
  7. （不使用固定止损；若 config 里 EXEC_STOP_LOSS>0 才检查）

T+1：买入当日不判定卖出，判定基准是**数据日**（不是 now()），保证补跑历史可复现。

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
from config import v7 as V7
# ★ 2026-12-05：规则判定统一走 `engine.v7_exit.decide()`（与 exit_v7 / 回测同源）
from engine.v7_exit import ExitState, decide
from collections import defaultdict
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "reports" / "sell_v7.json"
POS_FILE = ROOT / "data" / "live" / "v7_positions.json"

# 卖点阈值唯一源 = config/v7.py（与 exit_v7.py 读同一份，禁止在此另写数值）
DUMP_VOL_MULT = V7.EXIT_DUMP_VOL_MULT
SEC_WEAK_DAYS = V7.EXIT_SEC_WEAK_DAYS
SEC_DROP_PCT = V7.EXIT_SEC_DROP_PCT
MA_WIN = V7.EXIT_MA_WINDOW


def main() -> int:
    if not POS_FILE.exists():
        print("当前无持仓（data/live/v7_positions.json 不存在）")
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps({"date": None, "sells": []}, ensure_ascii=False, indent=1), encoding="utf-8")
        return 0
    pos = json.loads(POS_FILE.read_text(encoding="utf-8")).get("positions", [])
    if not pos:
        print("当前无持仓")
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

    # ★ 2026-12-05（D4）：旧的 `ma(c, w)` 已删除 —— 它返回 nil 判断用「窗口长度」而非
    #   「有效收盘数」，且被 `_ma7_live`（含当日）取代。个股 MA7 只有 `_ma7_live` 一处实现。
    def vma(c, w=5):
        vals = [float(((mkt.get(days[k]) or {}).get(c) or {}).get("amount") or np.nan) for k in range(i-w, i)]
        return float(np.nanmean(vals)) if len(vals) == w else np.nan

    # ★ 先把实时行情取回来：大盘判定必须用实时价，不能用昨收
    try:
        from datahub.realtime import fetch_quotes
        _codes = [p["code"] for p in pos] + ["000001.SH"] + [v["code"] for v in etf.values() if v.get("code")]
        _q, _ = fetch_quotes(_codes)
        _live_ok = bool(_q)
    except Exception as _e:  # noqa: BLE001
        print(f"[warn] 实时行情获取失败：{_e}", file=sys.stderr)
        _q, _live_ok = {}, False
    # 大盘：MA7 只取「今天之前」的 7 个收盘；价格优先用实时价（盘中）
    # ★ 2026-12-06 审计（A4）：原先这里**直接调 Tushare 的指数日线接口且不在 try 内**
    #   ⇒ 断网/无权限时脚本在取数处抛异常退出（连「卖出提示」都发不出去），且与
    #   P0-3「指数统一走 engine.v7_index、本地优先」的承诺不一致（这是第 4 个直调点）。
    #   现改为 `load_sse()`：本地 sse_daily.pkl 优先、缺口才补、来源写进输出。
    from engine.v7_index import load_sse
    try:
        _icl, _iamt, _idx_info = load_sse(days)
        _closes = [float(x) for x in _icl]
        # 以**数据日 d** 为界（不是 now()）：与 exit_v7 / 回测同口径，收盘后跑不会多算一天。
        _prior = [c for t_, c in zip(days, _closes) if t_ < d]
        _prior = [c for c in _prior if np.isfinite(c)]
        mkt_ma7 = float(np.mean(_prior[-MA_WIN:])) if len(_prior) >= MA_WIN else np.nan
        _idx_px = float(_closes[i]) if np.isfinite(_closes[i]) else np.nan
        _idx_err = None
    except Exception as _e:  # noqa: BLE001
        mkt_ma7, _idx_px = np.nan, np.nan
        _idx_info, _idx_err = {}, f"{type(_e).__name__}: {_e}"
        print(f"[warn] 上证指数不可用：{_idx_err} ⇒ 大盘判定跳过（不清仓）", file=sys.stderr)
    _live_idx = (_q.get("000001.SH") or {}).get("price")
    if _live_idx and float(_live_idx) > 0:
        _idx_px = float(_live_idx)
    market_bad = bool(np.isfinite(mkt_ma7) and np.isfinite(_idx_px) and _idx_px < mkt_ma7)
    if np.isfinite(mkt_ma7) and np.isfinite(_idx_px):
        print(f"[大盘] 上证 {_idx_px:.2f} vs MA7 {mkt_ma7:.2f} ⇒ "
              + ("**跌破，触发全清**" if market_bad else "站上，正常"), file=sys.stderr)
    else:
        print(f"[大盘] ⚠ 不可判定（指数或实时价缺失）⇒ 不清仓、其余卖点照常", file=sys.stderr)


    def _ma7_live(code):
        """个股 MA7 = **数据日之前** 7 个收盘的均值（不含当日），返回 (ma7, 有效收盘数)。

        ★ 2026-12-05（D4）两处修复：
          1. 旧写法 `range(i-6, i+1)` **包含数据日**，且在实时价存在时又把它拼成
             `vals[-6:] + [live]` ⇒ 相当于把「今天」算了两次，MA7 被今日价格拖向自己；
             exit_v7 / 回测内核用的都是**前 7 日不含当日**（`C[i-7:i]`），三处曾不一致。
          2. 旧调用方传 `ma_valid = 7 if 有值 else 0`（硬灌 7），绕过了 `MIN_MA_VALID`
             ⇒ 停牌复牌股只要 3 个收盘就能凑出 MA7 并触发「破位卖出」。
             现在返回**真实有效收盘数**，由 `decide()` 按 config.MIN_MA_VALID 判可判定。
        """
        vals = [float(((mkt.get(days[k]) or {}).get(code) or {}).get("close") or np.nan)
                for k in range(max(0, i - MA_WIN), i)]
        vals = [v for v in vals if np.isfinite(v)]
        if not vals:
            return np.nan, 0
        return float(np.mean(vals[-MA_WIN:])), len(vals[-MA_WIN:])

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
    _sent_lag_score = _SENT_SERIES.get(str(days[i - 1])) if i >= 1 else None
    _hold_lock = (_sent_lag_score is not None
                  and V7.SENT_HOLD_MAX >= 0
                  and int(_sent_lag_score) > int(V7.SENT_HOLD_MAX))
    if _hold_lock:
        print(f"[情绪] 滞后分 {_sent_lag_score}（盘中实时 {_sent_now}/{_sent_src}）> {V7.SENT_HOLD_MAX} ⇒ 今日**暂缓卖出**"
              f"（强势日持有，次日再看）")
    sells = []
    _t1_skip = 0
    today = d
    # T+1 判定基准日：
    #   盘中（有实时价）→ 判定日就是「今天」，用 now() 才对（数据日晚一天会让昨日买入被误锁）
    #   无实时价（收盘后/离线补跑）→ 判定日 = 数据日 d，保证结果可复现
    _judge_day = __import__("datetime").datetime.now().strftime("%Y%m%d") if _live_ok else d
    for p in pos:
        # T+1：买入当日不能卖（回测 `if p["date"] == d: continue` 同一约束）
        if str(p.get("entry_date") or "") >= _judge_day:
            _t1_skip += 1
            continue
        c = p["code"]
        q = (mkt.get(d) or {}).get(c)
        if not q:
            continue
        C = float(q["close"]); pct = float(q.get("pct_chg") or 0); amt = float(q.get("amount") or 0)
        _vol_ratio_live = None
        _live = (_q.get(c) or {}).get("price")
        _live_vol = (_q.get(c) or {}).get("vol")
        if _live_ok and _live:
            C = float(_live)
            _pre = float((_q.get(c) or {}).get("pre_close") or 0)
            if _pre > 0:
                pct = (C/_pre - 1) * 100
            # 盘中量：用实时成交量与 5 日均量比较（单位：手）
            if _live_vol:
                try:
                    _v_now = float(_live_vol)
                    _vv = [float(((mkt.get(days[k]) or {}).get(c) or {}).get("vol") or np.nan)
                           for k in range(i-5, i+1)]
                    _vv = [x for x in _vv if np.isfinite(x)]
                    _v5 = float(np.mean(_vv)) if _vv else np.nan
                    if np.isfinite(_v5) and _v5 > 0:
                        _vol_ratio_live = _v_now / _v5
                except (TypeError, ValueError):
                    _vol_ratio_live = None
        # ★ 2026-12-05（D4）：盘中/离线**同一套算法**（前 7 日不含当日 + 真实有效数），
        #   避免「有实时价走一条路、没有走另一条路」再次产生两个口径。
        m7, m7_cnt = _ma7_live(c)
        v5 = vma(c)
        entry = float(p.get("entry") or 0)
        s = ind.get(c) or p.get("sector")
        e = etf.get(s) if s else None

        # ---- 板块输入（盘中用实时 ETF 价，与旧实现一致）----
        _sec_ret = None
        _sec_weak_n = 0
        _sec_dump_live = False
        _pct_now = None
        if e:
            m2 = {dd: k for k, dd in enumerate(e["dates"])}
            j = m2.get(d)
            if j is not None:
                _cl = [float(x) for x in e["close"][:j+1]]
                _pct_now = float(e["pct"][j])
                _amt_now = float((e.get("amount") or [0] * (j + 1))[j])
                _eq = _q.get(e.get("code") or "") or {}
                _epx = _eq.get("price"); _epre = _eq.get("pre_close")
                # ★ 2026-12-05 修：只有「实时行情属于数据日之后」才把 ETF 现价追加到序列。
                #   收盘后跑（now==数据日）时，ETF 文件已含当日收盘，再追加一次会让序列
                #   出现两根同一天的 K 线 ⇒ 连弱天数被多算一天（实测 20261204 报「连弱2日」，
                #   实际只有 1 日）。回测/exit_v7 不会重复，这里对齐。
                # 判据改成「现价是否与序列最后一天相同」：相同说明拿到的是已收盘的同一根 K 线
                # （盘后/次日跑常见），追加会造成两根同日 K 线；不同才是真正的盘中价。
                _dup = bool(_cl) and abs(float(_epx) - _cl[-1]) < 1e-9
                if _live_ok and _epx and float(_epx) > 0 and not _dup:
                    _cl = _cl + [float(_epx)]
                    if _epre and float(_epre) > 0:
                        _pct_now = (float(_epx) / float(_epre) - 1) * 100
                    _eamt = _eq.get("amount_wan")
                    if _eamt:
                        _amt_now = float(_eamt) * 10.0
                _sec_ret = _pct_now / 100.0
                if len(_cl) >= MA_WIN + SEC_WEAK_DAYS:
                    weak = True
                    for _k in range(SEC_WEAK_DAYS):
                        _seg = _cl[:len(_cl) - _k]
                        _ma = np.mean(_seg[-MA_WIN - 1:-1])
                        if not (_seg[-1] < _ma):
                            weak = False
                            break
                    if weak:
                        _sec_weak_n = SEC_WEAK_DAYS
                _amt_hist = [float(x) for x in (e.get("amount") or [])[:j]]
                if len(_amt_hist) >= 5 and _pct_now is not None and _pct_now < 0:
                    _base = float(np.mean(_amt_hist[-5:]))
                    if _base > 0 and _amt_now > DUMP_VOL_MULT * _base:
                        _sec_dump_live = True

        # ---- 个股量：盘中用实时量比折算「等效成交额」，与 decide 的额比口径一致 ----
        _amt_eff = amt
        if _live_ok and _vol_ratio_live is not None and np.isfinite(v5) and v5 > 0:
            _amt_eff = v5 * _vol_ratio_live

        _mkt_ok = (None if not (np.isfinite(mkt_ma7) and np.isfinite(_idx_px))
                   else (not market_bad))
        _st = ExitState(
            code=c, sector=(s or ""), close=C, pct=pct,
            ma7=(float(m7) if np.isfinite(m7) else None),
            # ★ 2026-12-05（D4）：传**真实**有效收盘数（旧写法硬灌 7，绕过 MIN_MA_VALID）
            ma_valid=int(m7_cnt),
            entry=(entry or None),
            amt=(float(_amt_eff) if np.isfinite(_amt_eff) else None),
            vma5=(float(v5) if np.isfinite(v5) else None),
            sec_ret=_sec_ret, sec_weak=_sec_weak_n, sec_dump=_sec_dump_live,
            market_ok=_mkt_ok,
            market_close=(float(_idx_px) if np.isfinite(_idx_px) else None),
            market_ma7=(float(mkt_ma7) if np.isfinite(mkt_ma7) else None),
            sent_score=_sent_lag_score,
            # ★ 2026-12-06 审计修：止损改由 decide() 统一判定（与 exit_v7 / 回测同源）。
            #   此前本文件在 decide() 之外自己叠加了一段 `C/entry-1 <= -sl` 的 reason，
            #   而 exit_v7（收盘权威路径）没有 ⇒ 设了止损时两条路径结论不一致。
            stop_loss_pct=float(getattr(V7, "EXEC_STOP_LOSS", 0.0) or 0.0),
        )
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
            sells.append({"code": c, "name": p.get("name", c), "close": C,
                          "entry": entry, "pnl_pct": round((C/entry - 1)*100, 2) if entry else None,
                          "rule": _res["rule"], "reasons": reasons})
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"date": d, "data_date": d, "cache": _cache.name,
                               "index_source": (_idx_info or {}).get("source"),
                               "market_bad": bool(market_bad), "sells": sells},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"=== v7 卖点检查 · 数据日 {d}（{_cache.name}） · 实时 "
          f"{__import__('datetime').datetime.now().strftime('%H:%M')} ===")
    if market_bad:
        print("⚠ 大盘跌破 MA7 → 全部清仓")
    if not sells:
        print(f"持仓 {len(pos)} 只，均未触发卖点" + (f"（其中 {_t1_skip} 只为今日买入，T+1 不可卖）" if _t1_skip else ""))
    for s in sells:
        print(f"卖出 {s['name']}（{s['code']}）收盘 {s['close']}，盈亏 {s['pnl_pct']}%，原因：{'/'.join(s['reasons'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
