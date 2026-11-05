# -*- coding: utf-8 -*-
"""每日推荐跟踪台账：当日开盘买入 → 按系统规则（止盈/止损/120日）结算。

为什么要它（2026-11-05 用户要求 + 当天发现的 bug）
  此前只跟踪"首选"一只，而首选曾与「可下单清单」脱钩（5/5 不一致），
  导致用单只首选的收益去评价系统 —— 既不公平也不可执行。
  本tracker 跟踪**整份可下单清单**（等权），按系统真实规则结算，形成可审计的实盘台账。

规则（与回测同源）
  · 入场：推荐执行日（T）的**开盘价**，清单内等权
  · 止盈：推荐自带的 take_profit_1（缺失则用 entry×(1+6×atr_pct)）
  · 止损：推荐自带的 stop_loss（缺失则用 entry×(1−12×atr_pct)）
  · 到期：持有 120 个交易日按收盘平仓
  · 判定顺序：先判断当日是否触及止盈/止损（用 high/low），再判断到期
  · 成本：双边 0.20%（买入时一次性扣）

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

STATE = ROOT / "data" / "live" / "track_state.json"
COST = 0.0020
MAX_HOLD = 120
PICK_RE = re.compile(r"pick_(\d{8})_(\d{4})\.json$")


def _load_json(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def morning_pick(day: str):
    """取指定执行日的早盘产物（generated_at 在该日 09:30 前，取最新一份）。"""
    best = None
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
        if best is None or g > best[0]:
            best = (g, p, j)
    return best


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
                      "close": px}
    return out


def _bars(pro, code: str, start: str, end: str) -> list[dict]:
    try:
        df = pro.daily(ts_code=code, start_date=start, end_date=end)
    except Exception as _e:  # noqa: BLE001
        # 取不到日线不应静默：留痕后返回空，由上层决定跳过该票（不编造价格）
        print(f"[track] ⚠ {code} 日线取数失败（{type(_e).__name__}）", file=sys.stderr)
        return []
    if df is None or not len(df):
        return []
    df = df.sort_values("trade_date")
    return [{"date": str(r["trade_date"]), "open": float(r["open"]),
             "high": float(r["high"]), "low": float(r["low"]),
             "close": float(r["close"])} for _, r in df.iterrows()]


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
        recs = (j.get("result") or {}).get("buy_recommendations") or []
        bars_cache = {}
        for r in recs:
            code = r.get("ts_code")
            if not code:
                continue
            bars = bars_cache.get(code) or _bars(pro, code, today, today)
            if not bars:
                # 当日日线未发布（盘中/收盘前）⇒ 用实时快照的 open
                bars_cache.setdefault("_rt", _realtime_bars([r.get("ts_code") for r in recs]))
                rt = bars_cache.get("_rt") or {}
                if code in rt:
                    bars = [rt[code]]
            bars_cache[code] = bars
            if not bars:
                continue
            entry = bars[0]["open"]
            atr_pct = r.get("atr_pct")
            tp = r.get("take_profit_1")
            sl = r.get("stop_loss")
            if tp is None and atr_pct:
                tp = round(entry * (1 + 6 * float(atr_pct)), 2)
            if sl is None and atr_pct:
                sl = round(entry * (1 - 12 * float(atr_pct)), 2)
            state["positions"].append({
                "day": today, "code": code, "name": r.get("name"),
                "theme": r.get("theme"), "entry_date": today, "entry": entry,
                "tp": tp, "sl": sl, "pick_file": os.path.basename(p),
            })
            added.append((r.get("name"), entry, tp, sl))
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
                exit_px, exit_reason, exit_date = pos["sl"], "止损", b["date"]
                break
            if held >= MAX_HOLD:
                exit_px, exit_reason, exit_date = b["close"], "到期", b["date"]
                break
        if exit_px is None:
            pos["last"] = bars[-1]["close"]
            pos["last_date"] = bars[-1]["date"]
            pos["float_ret"] = pos["last"] / pos["entry"] - 1
            pos["held"] = held
            still.append(pos)
        else:
            gross = exit_px / pos["entry"] - 1
            rec = {**pos, "exit": exit_px, "exit_reason": exit_reason,
                   "exit_date": exit_date, "gross": gross, "net": gross - COST,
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
