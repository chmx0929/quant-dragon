#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""盘中实盘操作建议：用实时快照评估「昨天选出的候选池」今天该怎么做。

为什么单独写这个脚本
--------------------
`tushare` 的 `daily` / `limit_list_d` 都是**收盘后**才发布：
- `daily(trade_date=今日)` 在盘中返回 0 行
- `limit_list_d(trade_date=今日)` 在盘中同样返回 0 行

所以盘中想给操作建议，只能：
  1. 用**最近一个已完成交易日**的数据确定候选池与题材阶段
  2. 用 `rt_tick` 拿**实时快照**补今天的价格/涨跌幅/量能
  3. 把「旧买区」与「今日实时价」对照，判断触发/失效

⚠️ 这个方案隐含一个**假设：基准日 ≈ 昨日**（「阶段变化慢，隔夜可用」）。
   长假后第一个交易日该假设**不成立** —— 实测 2026-10-08：基准日 20260930，
   相隔 8 个日历日 / 5 个交易日，期间题材阶段完全可能已经切换。
   ⇒ 消费者（`scripts/build_live_report.py`）必须**把间隔算出来并显式标注**，
   不能一律写成「基于昨日」；否则会把 8 天前的判断说成是今天的建议。

输出：每只标的一份「今日操作卡」——买不买、买区、止损、以及触发条件。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR, resolve_trade_date  # noqa: E402
from datahub.freeze import REFUSED_STATUSES, frozen_write_json  # noqa: E402

OUT_DIR = DATA_DIR / "live"
OUT_DIR.mkdir(parents=True, exist_ok=True)


def _pro():
    from datahub.rate_limit import get_pro
    return get_pro()


def _f(x, d=2):
    try:
        return f"{float(x):.{d}f}"
    except Exception:  # noqa: BLE001
        return "—"


def snap(pro, code: str) -> dict | None:
    """实时快照。"""
    try:
        rt = pro.rt_tick(ts_code=code)
    except Exception as e:  # noqa: BLE001
        print(f"[live] {code} 快照失败: {str(e)[:60]}", file=sys.stderr)
        return None
    if not len(rt):
        return None
    r = rt.iloc[0]
    pre = float(r.get("pre_price") or 0)
    price = float(r.get("price") or 0)
    pct = (price / pre - 1) * 100 if pre else 0.0
    return {
        "ts_code": code, "name": str(r.get("name") or ""),
        "trade_time": str(r.get("trade_time") or ""),
        "price": price, "pre_close": pre, "pct_chg": round(pct, 2),
        "open": float(r.get("open_price") or 0),
        "high": float(r.get("high_price") or 0),
        "low": float(r.get("low_price") or 0),
        "volume": float(r.get("volume") or 0),
        "amount": float(r.get("amount") or 0),
        "ask1": float(r.get("ask_price1") or 0), "ask1_v": float(r.get("ask_volume1") or 0),
        "bid1": float(r.get("bid_price1") or 0), "bid1_v": float(r.get("bid_volume1") or 0),
    }


def load_pool(date: str) -> tuple[list[dict], dict]:
    """从昨日 theme_pick 报告取候选池，**并取同一份报告里的题材阶段**。

    ★ 修正：阶段此前读 `data/stages/stage_<date>.json`，那份文件是 `stage.py`
      命令行单独生成的快照，与 theme_pick 的运行时刻（乃至代码版本）都可能不一致。
      实测 20260929 就自相矛盾：阶段表写着"房地产=加速期·不可买"，
      候选池里却把房地产的票标成「推荐」——因为推荐是 theme_pick 当场按"发酵期"算出来的。
      现在统一以 theme_pick 报告自带的 themes 块为准，缺失时才回退到 stage 快照。
    """
    p = ROOT / "reports" / f"theme_pick_{date}.json"
    if not p.exists():
        return [], {}
    d = json.loads(p.read_text(encoding="utf-8"))
    pool = []
    for it in (d.get("buy_recommendations") or []):
        pool.append({**it, "_tier": "推荐"})
    for it in (d.get("watch_only") or []):
        pool.append({**it, "_tier": "观察"})
    stages = {}
    sp = ROOT / "data" / "stages" / f"stage_{date}.json"
    if sp.exists():
        stages = json.loads(sp.read_text(encoding="utf-8"))
    # theme_pick 报告里的阶段优先（与候选池同源、同时刻）
    for th, blk in (d.get("themes") or {}).items():
        stages[th] = {
            "stage_cn": blk.get("stage_cn"),
            "stage": blk.get("stage"),
            "buy_allowed": blk.get("buy_allowed"),
            "position_hint": blk.get("position_hint"),
        }
    return pool, stages


def calendar_risk(pro) -> dict:
    """下一个交易日与「再下一个交易日」之间的日历间隔 —— 长假风险量化。

    ★ 原先这段是报告里的硬编码文字（"10月1-8日休市"），换个日期就失真。
      这里从 trade_cal 算出真实间隔，报告再据此渲染。
    """
    now = datetime.now()
    today = now.strftime("%Y%m%d")
    try:
        end = (now + timedelta(days=45)).strftime("%Y%m%d")
        cal = pro.trade_cal(exchange="SSE", start_date=today, end_date=end)
        opens = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    except Exception:  # noqa: BLE001
        return {}
    # ★ 收盘后（>=15:00）"下一个交易日"必须严格晚于今天，否则报告会把已经走完的
    #   今天当成待执行日，长假提示的日期随之错位。
    if now.hour >= 15:
        opens = [d for d in opens if d > today]
    if not opens:
        return {}
    nxt = opens[0]
    after = opens[1] if len(opens) > 1 else ""
    idle = 0
    if after:
        idle = (datetime.strptime(after, "%Y%m%d")
                - datetime.strptime(nxt, "%Y%m%d")).days
    return {"as_of": today, "next_trade_date": nxt, "following_trade_date": after,
            "idle_days": idle,
            "gap_days": (datetime.strptime(nxt, "%Y%m%d")
                         - datetime.strptime(today, "%Y%m%d")).days if opens else 0}


def build(date: str | None = None) -> dict:
    """★ `date` 不设硬编码默认值（纪律 13）：不传即取最近一个已完成交易日。"""
    if not date:
        date = resolve_trade_date(None)[0]
    pro = _pro()
    pool, stages = load_pool(date)
    if not pool:
        return {"error": f"未找到 {date} 的候选池"}

    cards = []
    for it in pool:
        code = str(it.get("ts_code") or "")
        if not code:
            continue
        s = snap(pro, code)
        bl, bh = it.get("buy_low"), it.get("buy_high")
        # ★ theme_pick._mk_item 写出的键是 stop_loss；day_stop 是分时模块的参数名。
        #   这里保留 day_stop 兜底以便兼容旧版报告。
        stop = it.get("stop_loss", it.get("day_stop"))
        th = it.get("theme") or ""
        st = stages.get(th, {})
        card = {
            "ts_code": code, "name": it.get("name") or (s or {}).get("name", ""),
            "theme": th, "tier": it.get("_tier"),
            "route": it.get("route"),
            "stage_cn": st.get("stage_cn"), "buy_allowed": st.get("buy_allowed"),
            "plan_buy": [bl, bh], "plan_stop": stop,
            "live": s,
        }
        # 今日判定
        if s and bl and bh:
            px = s["price"]
            if px < bl * 0.985:
                card["verdict"] = "跌破买区·放弃"
                card["verdict_cls"] = "bad"
            elif px <= bh * 1.005:
                card["verdict"] = "仍在买区·可低吸"
                card["verdict_cls"] = "ok"
            elif px <= bh * 1.03:
                card["verdict"] = "略高于买区·等回踩"
                card["verdict_cls"] = "warn"
            else:
                card["verdict"] = "远离买区·不追"
                card["verdict_cls"] = "mute"
        elif s:
            card["verdict"] = "无预设买区·按分时信号"
            card["verdict_cls"] = "warn"
        else:
            card["verdict"] = "快照缺失"
            card["verdict_cls"] = "mute"
        cards.append(card)

    out = {
        "base_date": date,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "stages": {k: {"stage_cn": v.get("stage_cn"), "buy_allowed": v.get("buy_allowed"),
                       "position_hint": v.get("position_hint")}
                   for k, v in stages.items()},
        "calendar": calendar_risk(pro),
        "cards": cards,
    }
    p = OUT_DIR / f"live_{datetime.now().strftime('%Y%m%d_%H%M')}.json"
    # ★ P1-2（2026-10-04）：接入内容冻结。盘中快照**事后无法重建**（要当时的行情），
    #   价值最高，最不该被后来的重跑覆盖。文件名带 HHMM ⇒ 每次运行是新文件；
    #   `generated_at` 在 VOLATILE_KEYS 里 ⇒ 同一分钟内重跑也不会被误判成「内容漂移」。
    # ★ 用 `frozen_write_json`（**不是** `frozen_write_text`）：`.json` 产物的
    #   `seal()` / `check()` 走的是 `sha1_of_json_file`（会剔除 `generated_at`），
    #   用 text 版记的是**含 generated_at 的整文件哈希** ⇒ 两者对不上，
    #   `check` 会把每一个 live 快照都误报成「已漂移」。
    _st, _det = frozen_write_json(p, out, label="live", artifact_date=date)
    if _st in REFUSED_STATUSES:
        print(f"[live] ⚠ 未写入（{_st}）—— 该快照已封存且内容不同；"
              f"旧内容已保留。确要覆盖请加 QUANT_FREEZE=0 重跑。", file=sys.stderr)
    out["_path"] = str(p)
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None,
                    help="候选池基准日；不传则取最近一个已完成交易日")
    args = ap.parse_args()

    # ★ 2026-10-01：消除硬编码 `default="20260929"`（纪律 13）。
    #   此前次日直接跑默认值会静默拿到上一个交易日的数据，报告照样自洽。
    #   ⚠️ 同日踩坑：`resolve_trade_date()` 返回**元组** `(date, 来源说明)`，
    #   写成 `args.date = resolve_trade_date(...)` 会让 args.date 变成元组，
    #   `load_pool()` 拿它拼路径 ⇒ 直接报「未找到 <元组> 的候选池」。**必须解包**。
    args.date, _src = resolve_trade_date(args.date)
    print(f"[live] 基准日 {args.date}（{_src}）", file=sys.stderr)

    r = build(args.date)
    if r.get("error"):
        print(r["error"], file=sys.stderr)
        return 1

    print(f"\n{'='*78}")
    print(f"盘中实盘操作建议   基准日 {r['base_date']}   生成 {r['generated_at']}")
    print(f"{'='*78}\n")
    print("【题材阶段】")
    for k, v in r["stages"].items():
        flag = "可买" if v.get("buy_allowed") else "不可买"
        print(f"  {k:<12} {str(v.get('stage_cn') or ''):<10} {flag:<6} 仓位上限 {v.get('position_hint')}")
    print(f"\n【标的操作卡】共 {len(r['cards'])} 只\n")
    for c in r["cards"]:
        s = c.get("live") or {}
        print(f"  [{c['tier']}] {c['name']} ({c['ts_code']})  {c.get('theme')} · "
              f"{c.get('stage_cn') or '—'}")
        print(f"      现价 {_f(s.get('price'))}  涨跌 {s.get('pct_chg')}%  "
              f"今开 {_f(s.get('open'))}  高 {_f(s.get('high'))}  低 {_f(s.get('low'))}")
        pb = c.get("plan_buy") or []
        print(f"      计划买区 {pb[0] if pb else '—'} ~ {pb[1] if len(pb)>1 else '—'}  "
              f"止损 {c.get('plan_stop') or '—'}")
        print(f"      ★ 今日判定：{c['verdict']}")
        print()
    print(f"[live] → {r['_path']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
