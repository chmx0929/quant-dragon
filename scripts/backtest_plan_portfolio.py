#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""组合层「照着下单」回测 —— 唯一一个把**真实下单规则**和**资金约束**放在一起的模拟。

与既有三个回测的关系
--------------------
| 脚本 | 进场 | 离场 | 资金约束 |
|---|---|---|---|
| backtest_ab_tx | T+1 开盘市价 | 固定持有 N 日 | ❌ |
| backtest_portfolio | T+1 开盘市价 | 固定持有 N 日 + 可选止损 | ✅ |
| backtest_orderflow | **买区挂限价单** | **止盈/止损触发** | ❌（逐笔） |
| **本脚本** | **买区挂限价单** | **止盈/止损触发** | ✅ |

前三个各缺一块。缺资金约束时，逐笔算术均值会被误当成可实现收益；
缺真实下单规则时，"能不能买到""到点卖不卖得掉"根本没有被建模。
本脚本把两边补齐，因此它给出的资金曲线**才是照着下单能得到的资金曲线**。

规则（逐条可执行）
------------------
- **标的**：题材启动日（该题材当日涨停 ≥ min_limit 家）中通过 `low_absorb` 七条硬门槛的
  未涨停个股；题材内用 `quant.screen.sampling.stable_sample` 取票（与线上一致）。
- **进场**：信号日次日起，在**买区上沿**挂限价买单，有效期 `order_ttl` 日；
  当日最低价 ≤ 挂单价即成交，成交价 = min(开盘价, 挂单价)；一字涨停与流动性不足不顺延成交。
- **离场**：成交次日起逐日判定（T+1 制度）——
  开盘穿越止盈/止损按开盘价，盘中触及按触发价，同日双触**保守假设先止损**；
  `max_hold` 日内都未触发则按收盘清仓。
- **仓位**：等权，单笔 = 净值 / max_pos，整手取整；受 max_pos 与 per_theme 双约束。
- **成本**：买 0.175% / 卖 0.225%（含佣金、印花、滑点）。
- **环境开关**：可选只在指定市场环境下开新仓。

★ 价位公式调用 `quant.screen.levels.compute_levels`，与线上是**同一份代码**。
"""
from __future__ import annotations

import argparse
import bisect
import json
import math
import pickle
import statistics
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.backtest_ab_tx as TX  # noqa: E402
import scripts.backtest_orderflow as OF  # noqa: E402
import scripts.backtest_portfolio as PF  # noqa: E402
from config.settings import DATA_DIR, resolve_trade_date  # noqa: E402
from quant.backtest import cache as BC  # noqa: E402
from quant.screen.levels import EXIT_MODE, MAX_HOLD_DAYS, compute_levels  # noqa: E402
from quant.screen.sampling import stable_sample  # noqa: E402

RESULT_DIR = DATA_DIR / "backtest"
RESULT_DIR.mkdir(parents=True, exist_ok=True)
CACHE_DIR = RESULT_DIR / "cache"

import config.fees as F  # noqa: E402

# 仓位估算的近似费率；真实费率见 config/fees.py（含最低 5 元/笔，必须按笔计算）
BUY_FEE = 0.00175
SELL_FEE = 0.00225
INIT_CASH = 1_000_000.0
ORDER_TTL = 3

# ★ 兜底最长持有必须与线上同源（quant/screen/levels.MAX_HOLD_DAYS = 120）。
#   2026-09-30 之前这里硬编码 60，与线上 120 不一致 —— 后果不是"稍微差一点"，
#   而是同一套信号在 60 日口径下全部为负、在 120 日口径下为正（见 README 2.8）。
#   回测与线上若各写一个数，任何结论都无法映射到实际下单。
MAX_HOLD = MAX_HOLD_DAYS
WINDOW = 160
PLAN_CACHE = CACHE_DIR / "plan_orders_s2.pkl"

# ★ plan 结构版本（纪律 10「落盘派生物必须带口径指纹」）。
#   **只要改动 plan 里放什么字段，就必须 +1** —— 否则旧缓存会静默命中，
#   新逻辑读到缺字段的 plan 后**变成空操作而不报错**。
#   本项目的历史事故：`plan_orders.pkl` 是「结构止损年代」写的，改代码后仍命中，
#   结论从「全亏」翻到「全正」。
#   v2（2026-10-01）：plan 增加 `buy_low` —— P2-H 的「价格穿透买区不成交」口径需要它。
PLAN_SCHEMA = 2


def _bh_mdd(vals: list[float]) -> float:
    """买入并持有的最大回撤（%，正数）。

    ★ 2026-10-01（P1-3）：报告里「策略回撤是指数的近两倍」这句话原先靠
      **硬编码 14.73%** 支撑，口径一变就成了假数字。抽成函数后由 `run_sweep`
      与策略回撤一起落盘，报告现算现取。
    """
    if not vals:
        return 0.0
    peak = vals[0]
    mdd = 0.0
    for v in vals:
        if v > peak:
            peak = v
        elif peak > 0:
            mdd = max(mdd, (peak - v) / peak * 100)
    return mdd


# ============================================================ 阶段一：候选 + 挂单价位
def _zone_sig(zone: dict | None) -> str:
    """买区几何的缓存指纹（2026-10-01）。

    `None` ⇒ 空串（表示「用 levels 默认常量」，此时与参数化前的 plan 逐位一致）；
    否则用 8 位 md5。**不能只标 "custom"** —— 不同买区是不同的计划，
    共用一个文件会互相覆盖、或出现「用 A 的买区跑 B 的结论」（审计陷阱 122 / 纪律 10）。
    """
    if not zone:
        return ""
    import hashlib
    import json as _json
    raw = _json.dumps({k: zone[k] for k in sorted(zone)}, sort_keys=True)
    return "z" + hashlib.md5(raw.encode("utf-8")).hexdigest()[:8]


def _plan_cache_path(tp_mult: float | None, stop_mult: float | None,
                     per_theme: int, theme_sig: str | None = None,
                     zone_sig: str = "") -> Path:
    """挂单计划的缓存路径。带几何、**挂单池大小**、以及**题材来源指纹**。

    ★ 文件名必须同时包含：
      - 几何决定 plan 里的 stop / tp **数值**；
      - 挂单池大小决定 plan 里**有哪些票**；
      - **题材来源**（纯量价 / 含政策消息）决定**有哪些题材** ——
        它同样改变 plan 内容，是最容易被漏掉的一项。
      任一项不同就是两份不同的计划，共用一个文件会导致互相覆盖 + 每次重算，
      更糟的是「用 A 的口径算出来的计划去跑 B 的配置」而不报错（审计陷阱 122）。

    ★ 2026-10-01 实测事故：给寻优脚本加 `--news-dir` 并入消息题材后，
      因缓存名不含题材来源，**命中了纯量价的旧 plan**，结果与不加消息**逐位一致**
      （+114.87%），差点把「消息不生效」当成「消息无效」的结论。同源教训：纪律 10。
    """
    if tp_mult is None and stop_mult is None and not theme_sig and not zone_sig:
        return PLAN_CACHE
    ts = f"_{theme_sig}" if theme_sig else ""
    zs = f"_{zone_sig}" if zone_sig else ""
    return CACHE_DIR / f"plan_g_{tp_mult}_{stop_mult}_pt{per_theme}{ts}{zs}_s{PLAN_SCHEMA}.pkl"


def build_plans(days: list[str], mkt: dict, lims: dict, th_members: dict,
                hist: dict, per_theme: int = 3, min_limit: int = 3,
                use_cache: bool = True, tp_mult: float | None = None,
                stop_mult: float | None = None, theme_sig: str | None = None,
                zone: dict | None = None) -> dict[int, list[dict]]:
    """产出 {信号日下标: [挂单计划, ...]}。与仓位/环境配置无关，只算一次并缓存。

    ★ 离场几何（tp_mult / stop_mult）、挂单池大小（per_theme）、以及
      **题材来源（theme_sig）** 都会改变 plan 内容，
      因此**必须按它们分文件缓存 + 记指纹** —— 共用一份缓存会把不同口径的结果混在一起，
      是审计陷阱 122「产物命名被开关覆盖」的同一类错误。

    ★ 2026-10-01 追加：**买区几何（zone）同样改变 plan 内容**（它直接决定 buy_low/buy_high），
      所以也必须进缓存名。`zone=None` ⇒ 用 `levels` 的模块常量（= 参数化之前的硬编码值），
      此时指纹为空串、与既有的 `_s2` 缓存**同名命中**，不浪费一次重算。
    """
    zone_sig = _zone_sig(zone)
    cache_path = _plan_cache_path(tp_mult, stop_mult, per_theme, theme_sig, zone_sig)

    # 低吸路径的止盈倍数：只覆盖 strong / normal 两档（涨停股分支不参与标定，
    # 且本脚本的 plan 会直接跳过涨停股）。t2 在 tp1_full 模式下不参与模拟，仅作展示，
    # 故统一取 1.5×t1。
    tpm = None
    if tp_mult is not None:
        tpm = {"strong": (tp_mult, tp_mult * 1.5), "normal": (tp_mult, tp_mult * 1.5)}

    # ★ 缓存指纹（2026-09-30 补）。
    #   旧实现只校验 `ndays == len(days)` —— 天数没变就算命中。后果实测：
    #   `plan_orders.pkl` 是在「结构止损」年代写的，止损被算到买区**上方**
    #   （stop 8.39 / entry_mid 7.69），而代码已改成 `entry_mid − 6×ATR`（4.21）。
    #   缓存的校验通过了，于是 `planpf_*.json` 用一份**过期止损价**跑完了全部 10 个配置，
    #   结论是"全部亏损 −22%~−55%" —— 与体量相同的新 plan（+59.6%）完全相反。
    #   这与审计陷阱 122「产物命名被开关覆盖」同源：**只看条数，不看内容**。
    #   现在指纹覆盖：天数 / 候选池大小 / 题材门槛 / 止盈倍数 / 止损倍数 / 离场模式 /
    #   **题材来源（theme_sig）**。
    sig = {"ndays": len(days), "per_theme": per_theme, "min_limit": min_limit,
           "tp_mults": tpm, "stop_mult": stop_mult, "exit_mode": EXIT_MODE,
           "theme_sig": theme_sig, "zone": zone_sig}

    if use_cache and cache_path.exists():
        try:
            with cache_path.open("rb") as fh:
                d = pickle.load(fh)
        except Exception:  # noqa: BLE001
            d = None
        # ★ 只认带指纹的落盘格式。**不**为无指纹旧格式做兼容 ——
        #   兼容正是这次事故的成因：旧文件没有指纹 → 一律当作命中。
        #   宁可多算一次，不可用一份不知道口径的计划。
        if isinstance(d, dict) and d.get("plan"):
            plan, got = d["plan"], d.get("sig")
            if got == sig:
                print(f"[plan] 命中挂单计划缓存 {cache_path.name}"
                      f"（{sum(len(v) for v in plan.values())} 条）", file=sys.stderr)
                return plan
            print(f"[plan] 缓存 {cache_path.name} 指纹不匹配，重建"
                  f"（缓存 {got} ≠ 本次 {sig}）", file=sys.stderr)
        elif d is not None:
            print(f"[plan] 缓存 {cache_path.name} 无指纹（旧格式），重建", file=sys.stderr)

    plan: dict[int, list[dict]] = defaultdict(list)
    for i, d in enumerate(days):
        lim = lims.get(d) or set()
        if not lim:
            continue
        q = mkt[d]
        for th_name, mem in th_members.items():
            if len(lim & mem) < min_limit:
                continue
            ok: list[str] = []
            for c in mem:
                if c in lim:
                    continue
                row = q.get(c)
                h = hist.get(c)
                if not row or not h:
                    continue
                p = bisect.bisect_left(h["idx"], i)
                if p >= len(h["idx"]) or h["idx"][p] != i:
                    continue
                if TX.la_check(row["pct_chg"], (row.get("circ_mv") or 0) / 1e4,
                               (row.get("amount") or 0) / 1e5, row["turnover_rate"],
                               h["amt"], h["c"], p):
                    continue
                ok.append(c)
            for c in stable_sample(sorted(ok), per_theme):
                h = hist[c]
                p = bisect.bisect_left(h["idx"], i)
                lv = compute_levels(OF._rows_window(h, p), tp_mults=tpm,
                                    stop_atr_mult=stop_mult, zone=zone)
                if lv is None or lv.is_limit_up or lv.buy_high <= 0 or lv.atr <= 0:
                    continue
                plan[i].append({
                    "code": c, "theme": th_name, "buy_high": lv.buy_high,
                    # ★ v2：buy_low 供 P2-H「价格穿透买区」口径使用
                    "buy_low": lv.buy_low,
                    "stop": lv.stop_loss, "tp": lv.take_profit_1,
                    "atr": lv.atr, "entry_mid": lv.entry_mid,
                })
    plan = dict(plan)
    # ★ 2026-10-01（P1-2）：写盘失败不再静默（原为 `except Exception: pass`）。
    BC.dump_pickle(cache_path, {"sig": sig, "days": len(days), "plan": plan}, tag="plan")
    print(f"[plan] 挂单计划 {sum(len(v) for v in plan.values())} 条，"
          f"覆盖 {len(plan)} 个信号日（几何 {cache_path.stem}）", file=sys.stderr)
    return plan


# ============================================================ 阶段二：组合模拟
def simulate(cfg: dict, days: list[str], mkt: dict, hist: dict,
             plan: dict[int, list[dict]], regime: dict[str, str]) -> dict:
    # ★ 2026-10-11（跳空研究）：`record_detail=True` 时在 trades/positions 里附带成交细节
    #   （买入端 open/low、买区上下沿、跳空穿透、离场价），供「接飞刀」分解使用。
    #   **默认 False ⇒ 字段集与行为完全不变**，不影响任何既有结果与指纹。
    rd = bool(cfg.get("record_detail"))
    cash = cfg["init_cash"]
    positions: list[dict] = []
    pending: list[dict] = []
    held: set[str] = set()
    equity_curve: list[float] = []
    trades: list[dict] = []
    rej = defaultdict(int)
    # ★ P2-I：每笔成交的**参与率** = 名义金额 / 当日成交额（元）。
    #   用来回答「这套策略能吃多大资金」，而不是靠拍脑袋。
    parts: list[float] = []
    n_fills = 0

    for k, d in enumerate(days):
        q = mkt.get(d, {})

        # ---------- 1) 离场 ----------
        still: list[dict] = []
        for pos in positions:
            row = q.get(pos["code"])
            if not row:
                still.append(pos)                  # 停牌：继续持有
                continue
            if k <= pos["entry_idx"]:              # T+1：成交当日不得卖
                still.append(pos)
                continue
            # 跌停不可卖适用于所有离场原因，包括跳空止损/止盈。
            if TX._is_one_word(row) and (row.get("pct_chg") or 0) < 0:
                rej["exit_locked"] += 1
                still.append(pos)
                continue
            o, hh, ll, cl = row["open"], row["high"], row["low"], row["close"]
            px = None
            reason = ""
            if pos["stop"] and o <= pos["stop"]:
                px, reason = o, "stop_gap"
            elif o >= pos["tp"]:
                px, reason = o, "tp_gap"
            elif pos["stop"] and ll <= pos["stop"]:
                px, reason = pos["stop"], "stop"
            elif hh >= pos["tp"]:
                px, reason = pos["tp"], "tp"
            elif k >= pos["exit_idx"]:
                if TX._is_one_word(row) and (row.get("pct_chg") or 0) < 0:
                    pos["exit_idx"] = k + 1        # 一字跌停卖不掉 → 顺延
                    still.append(pos)
                    continue
                px, reason = cl, "timeout_close"
            if px is None or px <= 0:
                still.append(pos)
                continue
            gross = pos["shares"] * px
            cash += F.sell_cash(gross, pos["code"])
            _tr = {"code": pos["code"], "theme": pos["theme"],
                   "ret": F.sell_cash(gross, pos["code"]) / pos["cost"] - 1,
                   "reason": reason, "hold": k - pos["entry_idx"]}
            if rd:
                _tr.update({
                    "entry_px": pos["entry_px"], "exit_px": px,
                    "stop": pos["stop"], "tp": pos["tp"],
                    "buy_low": pos.get("buy_low"), "buy_high": pos.get("buy_high"),
                    "entry_open": pos.get("entry_open"), "entry_low": pos.get("entry_low"),
                    "penetrated": pos.get("entry_penetrated"),
                    "exit_idx": k,
                })
            trades.append(_tr)
            held.discard(pos["code"])
        positions = still

        # ---------- 2) 挂单成交 ----------
        still_p: list[dict] = []
        for od in pending:
            if k > od["expire_idx"]:
                rej["order_expired"] += 1
                continue
            row = q.get(od["code"])
            if not row:
                still_p.append(od)                 # 停牌顺延
                continue
            if od["code"] in held:
                rej["already_held"] += 1
                continue
            if len(positions) >= cfg["max_pos"]:
                still_p.append(od)
                continue
            if (row.get("amount") or 0) < TX.MIN_AMOUNT:
                still_p.append(od)
                continue
            if TX._is_one_word(row) and (row.get("pct_chg") or 0) > 0:
                still_p.append(od)                 # 一字涨停挂不进
                continue
            # ★ 挂单价（限价单价格）。默认 = 买区上沿 `buy_high`（= 线上口径，逐位一致）。
            #   `order_px="entry_mid"` / `"buy_low"` 用来测「把限价挂低一点」的取舍：
            #   成交价更低（单笔利润更高）但成交率下降。见 optimize_buy_zone.py 的 W 族。
            opx = od["buy_high"]
            if cfg.get("order_px") == "entry_mid":
                opx = od.get("entry_mid") or od["buy_high"]
            elif cfg.get("order_px") == "buy_low":
                opx = od.get("buy_low") or od["buy_high"]
            if row["low"] > opx:
                still_p.append(od)                 # 未触及挂单价
                continue
            # ★ P2-H（2026-10-01）：**价格穿透买区**。
            #   两个用途，必须分开记：
            #     `fill_penetrated` = 实际发生的穿透成交笔数（**总是统计**，不改变成交）
            #       —— 它是「买区几何是否覆盖得住跳空」的直接度量；
            #     `penetrated`      = 仅在 `fill_no_penetrate=True` 时被**拒单**的笔数。
            #   语义：当开盘价已跌破整个买区（open < buy_low），「回踩到买区不破」这一
            #   低吸前提已失效；但买单是**前一交易日预挂**的可成交限价单，
            #   跳空低开时它必然以开盘价成交 ⇒ 默认口径**在机制上是成立的**。
            #   ⇒ 正确的应对不是事后拒单，而是**优化买区几何**（见 optimize_buy_zone.py）。
            if (row["open"] > 0 and od.get("buy_low")
                    and row["open"] < od["buy_low"]):
                rej["fill_penetrated"] += 1
                if cfg.get("fill_no_penetrate"):
                    rej["penetrated"] += 1
                    continue
            fill = min(row["open"], opx) if row["open"] > 0 else opx
            theme_n = sum(1 for p in positions if p["theme"] == od["theme"])
            if theme_n >= cfg["per_theme"]:
                rej["theme_full"] += 1
                continue
            cur_equity = cash + sum(
                p["shares"] * (q.get(p["code"], {}).get("close") or p["entry_px"])
                for p in positions)
            alloc = min(cash, cur_equity / cfg["max_pos"]) if cur_equity > 0 else 0.0
            shares = math.floor(alloc / (fill * (1 + BUY_FEE)) / 100) * 100
            # ★ P2-I（2026-10-01）：**容量约束** —— 单笔名义金额不得超过
            #   当日成交额 × capacity_pct。tushare daily.amount 单位是**千元**，
            #   故成交额（元）= amount × 1000。
            #   默认 None = 不钳制（只为量化容量上界，不改变主口径数字）。
            day_amt_yuan = float(row.get("amount") or 0) * 1000.0
            if cfg.get("capacity_pct") and day_amt_yuan > 0:
                cap_notional = day_amt_yuan * float(cfg["capacity_pct"])
                cap_shares = math.floor(cap_notional / (fill * (1 + BUY_FEE)) / 100) * 100
                if cap_shares < shares:
                    rej["capacity_clipped"] += 1
                    shares = cap_shares
            if shares <= 0:
                rej["no_cash"] += 1
                continue
            rej["notional_sum"] = rej.get("notional_sum", 0.0) + shares * fill
            rej["notional_n"] = rej.get("notional_n", 0) + 1
            cost = F.buy_cash(shares * fill, od["code"])
            if cost > cash:
                shares = math.floor(cash / (fill * (1 + BUY_FEE)) / 100) * 100
                cost = F.buy_cash(shares * fill, od["code"]) if shares > 0 else 0.0
            if shares <= 0:
                rej["no_cash"] += 1
                continue
            cash -= cost
            held.add(od["code"])
            n_fills += 1
            if day_amt_yuan > 0:
                parts.append(shares * fill / day_amt_yuan)
            # ★ `anchor_to_fill`：止盈/止损**随实际成交价重锚**（= 成交后再挂止盈止损，
            #   真实交易里就是这么做的）。默认 False ⇒ 用计划里的绝对价位（逐位一致）。
            #   跳空低开时计划价位基于 `entry_ref`，而实际成交价低得多 ⇒
            #   单笔真实风险/收益距离被放大；重锚相当于把「6×ATR」重新对齐到成交价。
            st_px, tp_px = od["stop"], od["tp"]
            if cfg.get("anchor_to_fill") and od.get("stop", 0.0) > 0 and od.get("atr", 0.0) > 0:
                sm_ = (od.get("entry_mid", 0.0) - od["stop"]) / od["atr"]
                tm_ = (od["tp"] - od.get("entry_mid", 0.0)) / od["atr"]
                st_px = round(fill - sm_ * od["atr"], 2) if sm_ > 0 else od["stop"]
                tp_px = round(fill + tm_ * od["atr"], 2) if tm_ > 0 else od["tp"]
            _pos = {"code": od["code"], "theme": od["theme"],
                    "shares": shares, "cost": cost, "entry_px": fill,
                    "entry_idx": k, "stop": st_px, "tp": tp_px,
                    "exit_idx": k + cfg["max_hold"]}
            if rd:
                _pos.update({
                    "buy_low": od.get("buy_low"), "buy_high": od.get("buy_high"),
                    "entry_open": row["open"], "entry_low": row["low"],
                    "entry_penetrated": bool(od.get("buy_low") and row["open"] > 0
                                             and row["open"] < od["buy_low"]),
                })
            positions.append(_pos)
        pending = still_p

        # ---------- 3) 估值 ----------
        equity = cash + sum(p["shares"] * (q.get(p["code"], {}).get("close")
                                           or p["entry_px"]) for p in positions)
        equity_curve.append(equity)

        # ---------- 4) 下新单（执行前一日信号）----------
        if regime.get(d, "unknown") not in cfg["allowed_regimes"]:
            continue
        nxt = k + 1
        if nxt >= len(days):
            continue
        for od in plan.get(k, []):
            if od["code"] in held or any(x["code"] == od["code"] for x in pending):
                continue
            pending.append({**od, "expire_idx": nxt + ORDER_TTL - 1})

    final = equity_curve[-1] if equity_curve else cfg["init_cash"]
    rets = [t["ret"] * 100 for t in trades]
    by_reason = defaultdict(int)
    for t in trades:
        by_reason[t["reason"]] += 1
    geo = 1.0
    for x in rets:
        geo *= (1 + x / 100)
    geo = (geo ** (1 / len(rets)) - 1) * 100 if rets and geo > 0 else 0.0
    peak, mdd = cfg["init_cash"], 0.0
    for e in equity_curve:
        peak = max(peak, e)
        mdd = max(mdd, (peak - e) / peak * 100 if peak else 0)
    yrs = len(days) / 244.0
    res = {
        "final_equity": round(final, 2),
        "total_return_pct": round((final / cfg["init_cash"] - 1) * 100, 2),
        "cagr_pct": round(((final / cfg["init_cash"]) ** (1 / yrs) - 1) * 100, 2) if yrs > 0 and final > 0 else -100.0,
        "max_drawdown_pct": round(mdd, 2),
        "n_trades": len(trades),
        "trades_per_year": round(len(trades) / yrs, 1) if yrs else 0,
        "trade_mean_pct": round(statistics.mean(rets), 3) if rets else 0.0,
        "trade_geo_pct": round(geo, 3),
        "trade_median_pct": round(statistics.median(rets), 3) if rets else 0.0,
        "trade_win_pct": round(100 * sum(1 for x in rets if x > 0) / len(rets), 1) if rets else 0.0,
        "hold_mean_days": round(statistics.mean([t["hold"] for t in trades]), 1) if trades else 0.0,
        "by_reason": dict(by_reason),
        "rejects": dict(rej),
        "participation": _part_stats(parts),
        "n_fills": n_fills,
        # ★ 穿透成交占比（不改变成交，只度量买区几何对跳空的覆盖能力）
        "penetration": {
            "n_penetrated_fills": rej.get("fill_penetrated", 0),
            "n_fills": n_fills,
            "pct": (round(100.0 * rej.get("fill_penetrated", 0) / n_fills, 2)
                    if n_fills else 0.0),
        },
        "equity_curve": [round(x, 2) for x in equity_curve],
        "dates": list(days),
    }
    if rd:                       # 仅在显式要求时附带逐笔明细（默认不返回，行为不变）
        res["trades"] = trades
    return res


def _part_stats(parts: list[float]) -> dict:
    """参与率分布（P2-I）。参与率 = 单笔名义金额 / 当日成交额。

    ★ 这是**策略容量的直接度量**：若中位参与率是 p，则想再放大 k 倍资金、
      仍把参与率压在 1% 以内，容量上界 ≈ 当前本金 × (0.01 / p)。
      比「拍一个金额上限」诚实得多。
    """
    if not parts:
        return {"n": 0}
    s = sorted(parts)

    def q(f):
        i = min(len(s) - 1, max(0, int(round(f * (len(s) - 1)))))
        return s[i]

    return {"n": len(s),
            "p50_pct": round(q(0.50) * 100, 4),
            "p90_pct": round(q(0.90) * 100, 4),
            "p99_pct": round(q(0.99) * 100, 4),
            "max_pct": round(s[-1] * 100, 4),
            "mean_pct": round(statistics.mean(s) * 100, 4)}


def default_cfgs() -> list[dict]:
    base = {"source": "B2", "per_theme": 3, "allowed_regimes": ("up", "down", "range", "unknown"),
            "max_hold": MAX_HOLD, "init_cash": INIT_CASH}
    out = []
    for n in (5, 10, 20, 50):
        out.append(dict(base, max_pos=n, label=f"仓{n}·全环境"))
    for n in (5, 10, 20, 50):
        out.append(dict(base, max_pos=n, allowed_regimes=("up", "range"),
                        label=f"仓{n}·仅up+range"))
    out.append(dict(base, max_pos=20, per_theme=1, label="仓20·每题材1只"))
    out.append(dict(base, max_pos=20, per_theme=2, allowed_regimes=("up", "range"),
                    label="仓20·每题材2只·up+range"))
    return out


# ============================================================ 离场几何扫参
# ★ 为什么需要这个入口：2026-09-30 的离场几何标定（README 2.8）最初是用一个临时脚本跑的，
#   结果写进了文档但**代码没留下** ⇒ 数字不可复现。审计陷阱 130/132 的同类问题。
#   这里把扫参固化成正式入口，并复用 `plan_g_<tp>_<stop>_pt<n>.pkl` 分几何缓存。
#
# ★★ 读结果时必须同时看 `plan_per_theme`：同一几何在「挂单池 1 只/题材」与
#   「3 只/题材」下结论会**互相翻转**（tp6/stop6·120日：+87.20% ↔ +16.59%）。
#   所以 `--sweep` 默认池 = `--per-theme`，而 `--plan-per-theme` 可以单独指定、
#   产物文件名会自动带上池大小，避免两组结果互相覆盖。
#
# 格式：(止盈 ATR 倍数, 止损 ATR 倍数 | None=不设止损, 最长持有交易日)
GEOMS: list[tuple] = [
    (1.8, 4.0, 120),      # 旧线上止盈 1.8（对照）
    (1.8, None, 120),     # 旧止盈 + 不设止损
    (2.5, 2.5, 120),
    (3.5, 4.0, 120),
    (4.5, 5.0, 120),
    (6.0, 4.0, 120),
    (6.0, 6.0, 120),      # ★ 线上定稿
    (6.0, 6.0, 60),
    (6.0, 6.0, 30),
    (6.0, 6.0, 250),
    (8.0, 8.0, 120),
]


def _geom_label(tp: float, stop: float | None, mh: int) -> str:
    return f"tp{tp:g}/stop{'无' if not stop else f'{stop:g}'}·{mh}日"


def sweep_cfgs(tp: float, stop: float | None, max_hold: int,
               max_pos: int = 20, per_theme: int = 1,
               regimes: tuple = ("up", "down", "range", "unknown")) -> list[dict]:
    """同一个离场几何下，要跑的资金约束配置（默认单个）。"""
    lbl = _geom_label(tp, stop, max_hold)
    if len(regimes) == 2:
        lbl += "·up+range"
    return [{"source": "B2", "max_pos": max_pos, "per_theme": per_theme,
             "allowed_regimes": tuple(regimes), "max_hold": max_hold,
             "init_cash": INIT_CASH, "label": lbl}]


def run_sweep(start="20240101", end=None, min_limit=3, max_themes=40,
              geoms=None, per_theme=1, max_pos=20,
              regimes=("up", "down", "range", "unknown"),
              plan_per_theme: int | None = None) -> dict:
    """对每个离场几何各跑一次组合模拟。数据只加载一次，plan 按几何缓存。

    ★ 注意 `per_theme` 与 `plan_per_theme` 是**两个不同的参数**，同名会误用：
      - `plan_per_theme`：**造计划时**每个题材每天留几只候选（决定挂单池大小）
      - `per_theme`     ：**组合里**同一题材最多同时持有几只
      实测（tp6/stop6·60日，仓位20，均只允许同题材持 1 只）：
        挂单池 1 只/题材 → +31.54%；挂单池 3 只/题材 → +59.63%。
      同一份信号、同一套离场规则，只因候选池大小不同就差 28pp ——
      所以扫参结果必须连同这个口径一起报告，否则无法比对。
      默认 `plan_per_theme = per_theme`（与 sweep 的历史口径一致）。
    """
    if plan_per_theme is None:
        plan_per_theme = per_theme
    # ★ end 默认 None ⇒ 取最近已完成交易日（纪律 13）；不再静默沿用固定历史日。
    end, _src = resolve_trade_date(end)
    pro = TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = TX.load_market(pro, days)
    lims = TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    th_members = PF.load_themes_cached(pro, max_themes)
    idx_close = PF.load_index(pro, start, end)
    regime = TX.market_regime(pro, days)
    hist = OF.build_hist_ohlc(mkt, days, set().union(*th_members.values()))
    print(f"[geom] 载入 {len(days)} 日 / {len(th_members)} 板块 / "
          f"{len(set().union(*th_members.values()))} 只成分股 "
          f"（挂单池 {plan_per_theme} 只/题材）", file=sys.stderr)

    results = []
    for tp, stop, mh in (geoms or GEOMS):
        plan = build_plans(days, mkt, lims, th_members, hist, plan_per_theme,
                           min_limit, tp_mult=tp, stop_mult=stop)
        for cfg in sweep_cfgs(tp, stop, mh, max_pos, per_theme, regimes):
            r = simulate(cfg, days, mkt, hist, plan, regime)
            r["label"] = cfg["label"]
            r["cfg"] = {k: (list(v) if isinstance(v, tuple) else v)
                        for k, v in cfg.items() if k != "label"}
            r["geom"] = {"tp_mult": tp, "stop_mult": stop, "max_hold": mh}
            r["plan_orders"] = sum(len(v) for v in plan.values())
            results.append(r)
            print("[geom] %-28s 期末%10.0f 收益%+8.2f%% 回撤%6.2f%% 交易%5d "
                  "单笔均%+6.3f%% 中位%+7.3f%% 均持%5.1f日"
                  % (cfg["label"], r["final_equity"], r["total_return_pct"],
                     r["max_drawdown_pct"], r["n_trades"], r["trade_mean_pct"],
                     r["trade_median_pct"], r["hold_mean_days"]), file=sys.stderr)

    bench = 0.0
    bench_mdd = 0.0
    if idx_close:
        ds = [d for d in days if d in idx_close]
        if ds:
            bench = (idx_close[ds[-1]] / idx_close[ds[0]] - 1) * 100
            # ★ 2026-10-01（P1-3）：基准的最大回撤也落盘 —— 报告里原先**硬编码** 14.73%，
            #   口径一变就变成假数字。基准回撤是「策略回撤是不是指数的近两倍」的判据，
            #   必须与策略回撤同源现算。
            bench_mdd = _bh_mdd([idx_close[d] for d in ds])
    # 等权买入持有全部题材成分股（公平基准）
    eq_ret = 0.0
    first, last = days[0], days[-1]
    codes = sorted(set().union(*th_members.values()))
    rets = []
    for c in codes:
        a = (mkt.get(first) or {}).get(c)
        b = (mkt.get(last) or {}).get(c)
        if a and b and a["close"] > 0:
            rets.append(b["close"] / a["close"] - 1)
    if rets:
        eq_ret = statistics.mean(rets) * 100
    return {"window": {"start": days[0], "end": days[-1], "days": len(days),
                       "min_limit": min_limit, "themes": len(th_members),
                       "order_ttl": ORDER_TTL, "exit_mode": EXIT_MODE,
                       "sweep_target": {"max_pos": max_pos, "per_theme": per_theme,
                                        "plan_per_theme": plan_per_theme,
                                        "regimes": list(regimes)}},
            "benchmark_index_pct": round(bench, 2),
            "benchmark_index_mdd_pct": round(bench_mdd, 2),
            "benchmark_equal_weight_pct": round(eq_ret, 2),
            "n_bench_codes": len(rets),
            "results": results,
            "generated_at": datetime.now().isoformat(timespec="seconds")}


def run(start="20240101", end=None, min_limit=3, max_themes=40,
        per_theme=3, cfgs=None) -> dict:
    # ★ end 默认 None ⇒ 取最近已完成交易日（纪律 13）；不再静默沿用固定历史日。
    end, _src = resolve_trade_date(end)
    pro = TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = TX.load_market(pro, days)
    lims = TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    th_members = PF.load_themes_cached(pro, max_themes)
    idx_close = PF.load_index(pro, start, end)
    regime = TX.market_regime(pro, days)
    hist = OF.build_hist_ohlc(mkt, days, set().union(*th_members.values()))
    plan = build_plans(days, mkt, lims, th_members, hist, per_theme, min_limit)

    cfgs = cfgs or default_cfgs()
    results = []
    for cfg in cfgs:
        r = simulate(cfg, days, mkt, hist, plan, regime)
        r["label"] = cfg["label"]
        r["cfg"] = {k: (list(v) if isinstance(v, tuple) else v)
                    for k, v in cfg.items() if k != "label"}
        results.append(r)
        print("[pf2] %-22s 期末%9.0f 收益%+8.2f%% 回撤%6.2f%% 交易%5d 单笔均%+6.3f%% 几何%+6.3f%% 胜率%5.1f%%"
              % (cfg["label"], r["final_equity"], r["total_return_pct"],
                 r["max_drawdown_pct"], r["n_trades"], r["trade_mean_pct"],
                 r["trade_geo_pct"], r["trade_win_pct"]), file=sys.stderr)

    bench = 0.0
    if idx_close:
        ds = [d for d in days if d in idx_close]
        if ds:
            bench = (idx_close[ds[-1]] / idx_close[ds[0]] - 1) * 100
    return {"window": {"start": days[0], "end": days[-1], "days": len(days),
                       "min_limit": min_limit, "themes": len(th_members),
                       "order_ttl": ORDER_TTL, "exit_mode": EXIT_MODE,
                       "plan_orders": sum(len(v) for v in plan.values())},
            "benchmark_buy_hold_pct": round(bench, 2),
            "results": results,
            "generated_at": datetime.now().isoformat(timespec="seconds")}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20240101")
    ap.add_argument("--end", default=None,
                    help="YYYYMMDD；不传则取最近已完成交易日")
    ap.add_argument("--out", default=None)
    ap.add_argument("--sweep", action="store_true",
                    help="离场几何扫参模式（复现 README 2.8 的标定表）")
    ap.add_argument("--geom", action="append", default=None,
                    help="自定义几何，格式 tp:stop:maxhold（stop 用 none 表示不设止损）；"
                         "可重复。给了 --geom 则隐含 --sweep")
    ap.add_argument("--max-pos", type=int, default=20, help="扫参模式的并发持仓上限")
    ap.add_argument("--per-theme", type=int, default=1, help="扫参模式的每题材**持仓**上限")
    ap.add_argument("--plan-per-theme", type=int, default=None,
                    help="扫参模式的**挂单池**大小（造计划时每题材每天留几只候选）；"
                         "默认等于 --per-theme。它只决定可选标的有多少，与持仓上限无关，"
                         "但实测对结果影响很大（1 只/题材 vs 3 只/题材差 28pp）")
    ap.add_argument("--regimes", default="all",
                    help="扫参模式的环境开关：all 或 up,range")
    a = ap.parse_args()

    # ★ 不再硬编码默认日期（纪律 13）；resolve_trade_date 返回元组，必须解包。
    a.end, _src = resolve_trade_date(a.end)

    geoms = []
    for g in (a.geom or []):
        parts = g.split(":")
        if len(parts) != 3:
            print(f"[geom] 无法解析 --geom {g}（应为 tp:stop:maxhold）", file=sys.stderr)
            return 2
        geoms.append((float(parts[0]),
                      None if parts[1].lower() in ("none", "0", "无") else float(parts[1]),
                      int(parts[2])))

    if a.sweep or geoms:
        regimes = (("up", "range") if a.regimes.strip() != "all"
                   else ("up", "down", "range", "unknown"))
        r = run_sweep(a.start, a.end, geoms=geoms or None,
                      per_theme=a.per_theme, max_pos=a.max_pos, regimes=regimes,
                      plan_per_theme=a.plan_per_theme)
        p = Path(a.out) if a.out else RESULT_DIR / (
            f"plangeom_{a.start}_{a.end}" +
            (f"_pt{a.plan_per_theme}" if a.plan_per_theme else "") + ".json")
        slim = dict(r)
        slim["results"] = [{k: v for k, v in x.items() if k != "equity_curve"}
                           for x in r["results"]]
        p.write_text(json.dumps(slim, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n[geom] → {p}", file=sys.stderr)
        return 0

    r = run(a.start, a.end)
    p = Path(a.out) if a.out else RESULT_DIR / f"planpf_{a.start}_{a.end}.json"
    slim = dict(r)
    slim["results"] = [{k: v for k, v in x.items() if k != "equity_curve"} for x in r["results"]]
    p.write_text(json.dumps(slim, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in slim.items() if k != "results"}, ensure_ascii=False, indent=2))
    print(f"\n[planpf] → {p}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
