# -*- coding: utf-8 -*-
"""每日推荐跟踪台账：跟踪**顶部推荐**（`action.orders.rows`，与 3 仓等权线上执行同口径）。

2026-11-07 起，新建持仓按短打口径：开盘买入、真实费率；2026-11-14 起执行口径切为
config.strategy（当前：不设保护止损、第 3 日开盘卖；回退时改 EXEC_STOP_PCT/EXEC_EXIT_MODE）。
历史持仓保留其入场时的旧规则（120 日、原止盈止损），不被新口径追溯改写。

★ 口径沿革（两条要求互相拉扯，这里如实记录，不要只看一句）：
  · 2026-11-07：改为只跟 `action.orders.rows`（顶部推荐），避免「研究挂单池、考核另一套股票」；
  · 2026-11-13 曾改为跟 `result.buy_recommendations`（全部可下单建议），代价是台账与
    「每日 1 只 / 3 仓等权」脱钩；2026-11-14 最优口径对齐时改回 `action.orders.rows`，
    只跟顶部推荐；历史 `short3_stop8` / 全建议仓位保留，不追溯改写。

为什么要它（2026-11-05 用户要求 + 当天发现的 bug）
  此前只跟踪"首选"一只，而首选曾与「可下单清单」脱钩（5/5 不一致），
  导致用单只首选的收益去评价系统 —— 既不公平也不可执行。
  本tracker 跟踪**顶部推荐**（最多 3 条，3 仓等权），按系统真实规则结算，形成可审计的实盘台账。

新仓规则（2026-11-07 起）
  · 入场：执行日开盘价；开盘涨停不假设能买到
  · 止损：EXEC_STOP_PCT（当前 0=不设；回退 8 即入场价 −8%，跳空按开盘）
  · 到期：EXEC_EXIT_MODE（当前 open=第 3 个交易日开盘；close=收盘），不设固定止盈
  · 成本：整手 + config.fees（最低佣金、印花税、过户费、滑点）
  · 参考单笔名义金额 10 万元；真实账户收益会随仓位变化

状态
  data/live/track_state.json   —— 持仓 + 已平仓 + 累计统计（每日就地更新）
  每日输出：新增建仓 / 当日结算 / 累计战绩

用法
  python scripts/track_recommend.py            # 正常跑（收盘后）
  python scripts/track_recommend.py --dry      # 只打印不落盘
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import fees
from config.strategy import EXEC_EXIT_MODE, EXEC_STOP_PCT, SHORT_HOLD_DAYS
from quant.backtest.short_horizon import limit_price, valid_open

STATE = ROOT / "data" / "live" / "track_state.json"
COST = 0.0020                         # 仅用于**历史仓位**的旧结算口径
LEGACY_MAX_HOLD = 120                 # 旧仓默认规则；新仓读 SHORT_HOLD_DAYS
TRACK_NOTIONAL = 100_000.0            # 3 仓 × 10 万 = 30 万参考账户的单笔名义
PICK_RE = re.compile(r"pick_(\d{8})_(\d{4})\.json$")


def _load_json(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def morning_pick(day: str):
    """取指定执行日的**定稿**早盘产物（generated_at 该日 09:30 前）。

    ★ 2026-11-20：原先取「generated_at 最新」的一份 —— 若清晨有另一轮并发自动化
      在正式推送之后再写一份（实测 08:23 又写 TCL智家，而正式推送是 08:22 的良信股份），
      台账就会跟着**没推送的那一份**建仓，与推送/追踪表脱节。
      改为与追踪表同一条规则：优先**输入最完整**的一份（news_rows 最大），并列再取最晚。
    """
    rows = []
    for p in glob.glob(str(ROOT / "data" / "live" / "pick_*.json")):
        try:
            j = _load_json(p)
        except (OSError, ValueError):
            continue
        g = str(j.get("generated_at") or "")
        if len(g) < 16:
            continue
        d, hhmm = g[:10].replace("-", ""), g[11:16].replace(":", "")
        if d != day or hhmm > "0930":
            continue
        ts = ((j.get("result") or {}).get("theme_source") or {})
        try:
            nrows = int(ts.get("news_rows") or 0)
        except (TypeError, ValueError):
            nrows = 0
        rows.append((nrows, g, p, j))
    if not rows:
        return None
    rows.sort(key=lambda x: (x[0], x[1]))
    nrows, g, p, j = rows[-1]
    return (g, p, j)


def _realtime_bars(codes: list[str]) -> dict[str, dict]:
    """今日盘中：tushare 当日日线要收盘后才发布 ⇒ 用腾讯快照补一根"当日 bar"。
    close 用最新价（浮动盈亏即按此计），open/high/low 可直接用于止盈止损判定。"""
    from datahub.realtime import fetch_quotes
    q, _ = fetch_quotes(codes)
    out = {}
    for c in codes:
        v = q.get(c) or {}
        try:
            op = float(v.get("open") or 0)
            px = float(v.get("price") or 0)
        except (TypeError, ValueError):
            continue
        if op > 0 and px > 0:
            out[c] = {"date": datetime.now().strftime("%Y%m%d"), "open": op,
                      "high": float(v.get("high") or px), "low": float(v.get("low") or px),
                      "close": px, "pre_close": float(v.get("pre_close") or 0)}
    return out


_MARKET_CACHE: dict | None = None


def _market_cache() -> dict:
    """本地行情缓存（marketx）。Tushare 挂了/配额用尽时用它兜底 —— 缓存就是交易日历。"""
    global _MARKET_CACHE
    if _MARKET_CACHE is None:
        import pickle
        files = sorted((ROOT / "data" / "backtest" / "cache").glob("marketx_20220104_*.pkl"))
        try:
            _MARKET_CACHE = pickle.loads(files[-1].read_bytes()) if files else {}
        except (OSError, pickle.UnpicklingError) as e:  # noqa: BLE001
            print(f"[track] ⚠ 本地行情缓存读取失败（{type(e).__name__}）", file=sys.stderr)
            _MARKET_CACHE = {}
    return _MARKET_CACHE


def _bars_from_cache(code: str, start: str, end: str) -> list[dict]:
    """从 marketx 缓存取日线（兜底用）。"""
    mkt = _market_cache()
    out = []
    for d in sorted(mkt):
        if start <= d <= end:
            q = (mkt.get(d) or {}).get(code)
            if not q:
                continue
            try:
                out.append({"date": d, "open": float(q["open"]), "high": float(q["high"]),
                            "low": float(q["low"]), "close": float(q["close"]),
                            "pre_close": float(q.get("pre_close") or 0)})
            except (KeyError, TypeError, ValueError):
                continue
    return out


def _bars(pro, code: str, start: str, end: str) -> list[dict]:
    try:
        df = pro.daily(ts_code=code, start_date=start, end_date=end)
    except Exception as _e:  # noqa: BLE001
        # 取不到日线不应静默：留痕后走本地缓存兜底（缓存里是同一份日线）
        print(f"[track] ⚠ {code} 日线取数失败（{type(_e).__name__}）⇒ 用本地缓存兜底",
              file=sys.stderr)
        return _bars_from_cache(code, start, end)
    if df is None or not len(df):
        # ★ 2026-11-18：Tushare 配额用尽时返回**空 DataFrame 而非异常**，
        #   旧实现直接返回 [] ⇒ 持仓只剩当日实时 bar、held 被写成 0（实测 25 只全部归零）。
        cached = _bars_from_cache(code, start, end)
        if cached:
            print(f"[track] ⚠ {code} 接口返回空 ⇒ 用本地缓存兜底（{len(cached)} 根）",
                  file=sys.stderr)
        return cached
    df = df.sort_values("trade_date")
    return [{"date": str(r["trade_date"]), "open": float(r["open"]),
             "high": float(r["high"]), "low": float(r["low"]),
             "close": float(r["close"]),
             "pre_close": float(r.get("pre_close") or 0)} for _, r in df.iterrows()]


BACKUP_DIR = ROOT / "data" / "live" / "backup"


def _safe_write_state(state: dict) -> None:
    """★★ 2026-11-05 修 P0-3：台账写入的三重保护。

    台账是**不可重建**的实盘事实（已结算的真实盈亏），一次异常写坏 = 永久丢历史。
    原实现 `json.dump` 直接覆盖，没有任何护栏。三重保护：

      ① **先备份**：写入前把现有台账复制到 data/live/backup/track_state_<日期>_<时分>.json，
         保留最近 60 份 —— 写坏了还能回到上一版。
      ② **只增校验**：新内容的 closed 笔数 **少于** 旧的 ⇒ 直接拒绝写入
         （说明这次运行把历史记录弄丢了，多半是读取失败或筛选逻辑出错）。
      ③ **原子替换**：先写 .tmp 再 replace，避免"写到一半被杀"留下半截 JSON。
    """
    STATE.parent.mkdir(parents=True, exist_ok=True)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)

    old = None
    if STATE.exists():
        try:
            old = json.loads(STATE.read_text(encoding="utf-8"))
        except (OSError, ValueError) as _e:
            print(f"[track] ⚠ 旧台账不可读（{type(_e).__name__}）⇒ 先备份再覆盖", file=sys.stderr)
        # ① 备份
        try:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            bak = BACKUP_DIR / f"track_state_{stamp}.json"
            bak.write_bytes(STATE.read_bytes())
            olds = sorted(BACKUP_DIR.glob("track_state_*.json"))
            for f in olds[:-60]:                    # 只留最近 60 份
                try:
                    f.unlink()
                except OSError as _e:
                    # 清理旧备份失败不影响本次写入，但要留痕（静默会掩盖磁盘/权限问题）
                    print(f"[track] ⚠ 旧备份清理失败 {f.name}（{type(_e).__name__}）",
                          file=sys.stderr)
        except OSError as _e:
            print(f"[track] ⚠ 备份失败（{type(_e).__name__}），继续写入", file=sys.stderr)

    # ② 只增校验
    if old:
        n_old = len(old.get("closed") or [])
        n_new = len(state.get("closed") or [])
        if n_new < n_old:
            print(f"[track] ✗ 拒绝写入：已结算记录从 {n_old} 笔降到 {n_new} 笔"
                  f"（疑似读取失败或逻辑错误，历史不能变少）", file=sys.stderr)
            return
        for k in ("opened_days",):
            if len(state.get(k) or []) < len(old.get(k) or []) - 0:
                pass                                  # opened_days 允许裁剪，不校验

    # ③ 原子替换
    tmp = STATE.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    tmp.replace(STATE)
    print(f"\n台账已更新 → {STATE.relative_to(ROOT)}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--date", default=None, help="执行日 YYYYMMDD（默认今天）")
    a = ap.parse_args()
    today = a.date or datetime.now().strftime("%Y%m%d")

    state = {"positions": [], "closed": [], "opened_days": []}
    if STATE.exists():
        try:
            state = _load_json(STATE)
        except (OSError, ValueError) as _e:
            # 台账损坏必须留痕：静默重置会**丢掉全部历史**，是最危险的失败模式
            print(f"[track] ⚠ 台账不可读（{type(_e).__name__}）⇒ 本次按空台账继续，"
                  f"请检查 {STATE.name}", file=sys.stderr)
    state.setdefault("positions", [])
    state.setdefault("closed", [])
    state.setdefault("opened_days", [])

    from scripts.backtest_ab_tx import _pro
    pro = _pro()

    # ---------- 1) 当日新建仓 ----------
    added = []
    mp = morning_pick(today)
    if mp and today not in state["opened_days"]:
        g, p, j = mp
        recs = (((j.get("action") or {}).get("orders") or {}).get("rows") or [])
        as_of = str(j.get("as_of") or "")
        # ★ 2026-11-30：二选一自动记账 —— 主推（低吸）+ 右侧备选，按 10:30 状态择一。
        cands = []
        for r in recs:
            code = r.get("ts_code")
            if not code:
                continue
            cands.append({"code": code, "name": r.get("name"), "theme": r.get("theme"),
                          "kind": "低吸主推"})
        try:
            from engine.right_side import pick as _rs_pick
            _rs = _rs_pick(as_of) if as_of else None
            if _rs and _rs.get("code") and all(c["code"] != _rs["code"] for c in cands):
                cands.append({"code": _rs["code"], "name": _rs.get("name"),
                              "theme": "右侧", "kind": "右侧备选"})
        except Exception as _e:  # noqa: BLE001
            print(f"[track] 右侧候选不可用：{type(_e).__name__}", file=sys.stderr)

        # ★ 2026-11-30 最终：分钟级买点全部取消。
        #   扩样本（619 信号，2024-2026）实测：开盘 43.5%/+0.03%、回踩 41.4%/−0.29%、
        #   反抽 42.4%/+0.03% —— 三者无差异；此前 95 样本的「回踩 61.9%」是小样本噪声。
        #   ⇒ 建仓一律按**开盘价**，不再调用分钟数据。
        chosen = None
        if cands:
            chosen = next((c for c in cands if c["kind"] == "低吸主推"), cands[0])
        if chosen is None:
            print("[track] 今日无候选，不建仓", file=sys.stderr)
        else:
            code = chosen["code"]
            bars = _bars(pro, code, today, today)
            if not bars:
                rt = _realtime_bars([code]).get(code)
                bars = [rt] if rt else []
            entry_bar = bars[0] if bars else None
            if entry_bar is None:
                print(f"[track] {code} 无当日 bar，跳过建仓", file=sys.stderr)
            elif not valid_open(entry_bar):
                print(f"[track] {code} 开盘价无效，跳过建仓", file=sys.stderr)
            elif entry_bar["open"] >= limit_price(entry_bar["pre_close"], True) - 1e-8:
                print(f"[track] {chosen['name']} 开盘涨停，不假设竞价必成交，跳过", file=sys.stderr)
            else:
                # ★ 2026-11-30 最终修正：扩样本（619 个信号，2024-2026）实测——
                #   回踩 41.4%/−0.29%、反抽 42.4%/+0.03%、开盘 43.5%/+0.03%，
                #   三类无差异；此前 95 样本的 61.9% 是小样本噪声。
                #   ⇒ 取消 VWAP/反抽/破位全部规则，**回到开盘价买入**（最简单且不劣）。
                entry, entry_method = float(entry_bar["open"]), "open"
                shares = int(TRACK_NOTIONAL / entry / 100) * 100
                if shares <= 0:
                    print(f"[track] {chosen['name']} 买不起 1 手，跳过", file=sys.stderr)
                else:
                    tp = None
                    sl = round(entry * (1 - EXEC_STOP_PCT / 100), 2) if EXEC_STOP_PCT > 0 else None
                    state["positions"].append({
                        "day": today, "code": code, "name": chosen["name"],
                        "theme": chosen["theme"], "entry_date": today, "entry": entry,
                        "tp": tp, "sl": sl, "hold_days": SHORT_HOLD_DAYS,
                        "entry_method": entry_method, "choose_reason": chosen["kind"],
                        "shares": shares, "cost": fees.buy_cash(shares * entry, code),
                        "rule": "short3_exec", "pick_file": os.path.basename(p),
                    })
                    added.append((chosen["name"], entry, tp, sl))
        state["opened_days"].append(today)

    # ---------- 2) 更新并结算持仓 ----------
    closed_now = []
    still = []
    for pos in state["positions"]:
        bars = _bars(pro, pos["code"], pos["entry_date"], today)
        if not any(b["date"] == today for b in bars):
            rt = _realtime_bars([pos["code"]]).get(pos["code"])
            if rt:                     # 今日未收盘 ⇒ 追加实时 bar 用于浮动盈亏/触发判定
                bars = bars + [rt]
        if not bars:
            still.append(pos)
            continue
        exit_px, exit_reason, exit_date = None, None, None
        held = 0
        for b in bars[1:]:           # 入场当日之后
            held += 1
            if pos.get("tp") and b["high"] >= pos["tp"]:
                exit_px, exit_reason, exit_date = pos["tp"], "止盈", b["date"]
                break
            if pos.get("sl") and b["low"] <= pos["sl"]:
                # 跳空跌破止损只能按开盘成交，不能假设仍在止损价卖出
                exit_px = min(float(b["open"]), float(pos["sl"]))
                exit_reason, exit_date = "止损", b["date"]
                break
            if held >= int(pos.get("hold_days") or LEGACY_MAX_HOLD):
                # 与 config.strategy.EXEC_EXIT_MODE 对齐：open=第3日开盘卖；close=收盘卖。
                exit_px = b["open"] if EXEC_EXIT_MODE == "open" else b["close"]
                exit_px, exit_reason, exit_date = exit_px, "到期", b["date"]
                break
        if exit_px is None:
            pos["last"] = bars[-1]["close"]
            pos["last_date"] = bars[-1]["date"]
            pos["float_ret"] = pos["last"] / pos["entry"] - 1
            pos["held"] = held
            still.append(pos)
        else:
            gross = exit_px / pos["entry"] - 1
            if pos.get("rule") in ("short3_stop8", "short3_exec") and pos.get("shares"):
                proceeds = fees.sell_cash(pos["shares"] * exit_px, pos["code"])
                net = proceeds / pos["cost"] - 1
            else:
                net = gross - COST                  # 历史仓位沿用旧口径，不追溯改账
            rec = {**pos, "exit": exit_px, "exit_reason": exit_reason,
                   "exit_date": exit_date, "gross": gross, "net": net,
                   "held": held}
            state["closed"].append(rec)
            closed_now.append(rec)
    state["positions"] = still

    # ---------- 3) 汇总 ----------
    cl = state["closed"]
    nets = [c["net"] for c in cl]
    eq = 1.0
    for x in sorted(cl, key=lambda c: c["exit_date"]):
        eq *= (1 + x["net"])
    print(f"=== 推荐跟踪台账 · 执行日 {today} ===")
    if added:
        print(f"今日新建仓 {len(added)} 只（{os.path.basename(mp[1]) if mp else '—'}）：")
        for n, e, tp, sl in added:
            print(f"  {n} 买入 {e:.2f} 止盈 {tp} 止损 {sl}")
    elif not mp:
        print("今日无早盘产物（08:05 未跑或未落盘）⇒ 不建仓")
    else:
        print("今日清单已建过仓（幂等跳过）")
    if closed_now:
        print(f"\n今日结算 {len(closed_now)} 笔：")
        for c in closed_now:
            print(f"  {c['name']} {c['exit_reason']} {c['entry']:.2f}→{c['exit']:.2f} "
                  f"净 {c['net']*100:+.2f}%（持 {c['held']} 日）")
    if still:
        fl = [p.get("float_ret", 0) for p in still]
        print(f"\n持仓中 {len(still)} 只 · 浮动 {sum(fl)/len(fl)*100:+.2f}%（等权）")
        for p in still[:8]:
            print(f"  {p['name']} 成本 {p['entry']:.2f} 现价 {p.get('last', 0):.2f} "
                  f"{p.get('float_ret', 0)*100:+.2f}% 持 {p.get('held', 0)} 日")
    if nets:
        win = sum(1 for x in nets if x > 0)
        print(f"\n累计已结算 {len(nets)} 笔 · 胜率 {win/len(nets)*100:.1f}% · "
              f"平均 {sum(nets)/len(nets)*100:+.2f}% · 复利净值 {(eq-1)*100:+.2f}%")

    if not a.dry:
        _safe_write_state(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
