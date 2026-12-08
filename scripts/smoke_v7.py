#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v7 生产链的**端到端冒烟**（离线，只读磁盘产物 + 纯函数）。

为什么需要（2026-12-06 审计）
----------------------------
`scripts/smoke.py` 那 32 项断言的对象是 `theme_pick` / `playbook`（旧链路产物），
**不含 v7 的任何一步**：v7 唯一的端到端证据是手工跑 `parity_v7.py`（要跑一次回测，数分钟）。
结果就是「四件套全绿」这句话里，**没有任何一项真的验证过 v7 的输入→产物链条**。

本脚本补上这一段，全部离线、秒级：
  1. 基准产物 `reports/v7_base_latest.json` 自洽（笔数/累计/净额/逐笔字段/排序/收益区间）；
  2. 基准产物 `meta.params` 与 `config.as_backtest_args()` **逐项一致**
     （改了 config 却没重跑基准 ⇒ 这里立刻红，这正是「参数单一源」的硬约束）；
  3. 漏斗产物自校验闭合（各层剔除之和 + 存活 == 全库）；
  4. 卖点唯一实现 `engine.v7_exit.decide()` 的 4 条优先级（大盘清仓 / 止损 / 情绪抑制 / 无触发）。

用法
----
    E:/anaconda3/python.exe scripts/smoke_v7.py                    # 用最新产物
    E:/anaconda3/python.exe scripts/smoke_v7.py --funnel 20261204  # 指定漏斗日

退出码：0 全通过；1 有失败；2 产物缺失（先跑 `quant_v7.py run`）。
"""
from __future__ import annotations

import argparse
import json
from math import prod, sqrt
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

BASE = ROOT / "reports" / "v7_base_latest.json"
FUNNEL_DIR = ROOT / "reports"

N_PASS = N_FAIL = 0
FAILS: list[str] = []


def chk(name: str, ok: bool, detail: str | None = None) -> None:
    global N_PASS, N_FAIL
    if ok:
        N_PASS += 1
        print(f"[PASS] {name}" + (f"  ({detail})" if detail else ""))
    else:
        N_FAIL += 1
        FAILS.append(name)
        print(f"[FAIL] {name}" + (f"  ({detail})" if detail else ""))


def _latest_funnel() -> Path | None:
    fs = sorted(FUNNEL_DIR.glob("v7_funnel_*.json"))
    return fs[-1] if fs else None


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--funnel", default="", help="漏斗基准日 YYYYMMDD；默认取最新")
    a = ap.parse_args()

    if not BASE.exists():
        print(f"[error] 缺少基准产物 {BASE}（先跑 quant_v7.py run 或回测定稿）", file=sys.stderr)
        return 2
    base = json.loads(BASE.read_text(encoding="utf-8"))
    from config import v7 as V7

    # ---------- 1) 基准产物自洽 ----------
    tr = base.get("trades") or []
    chk("★基准 键齐全", all(k in base for k in
                        ("n", "win", "mean", "cum", "mdd", "net_cum", "by_year", "trades", "meta")),
        f"n={base.get('n')}")
    chk("★基准 n 与 trades 长度一致", int(base.get("n", -1)) == len(tr),
        f"n={base.get('n')} len(trades)={len(tr)}")
    chk("★基准 逐笔字段齐全（d/x/c/ret/why）",
        all(all(k in t for k in ("d", "x", "c", "ret", "why")) for t in tr))
    chk("★基准 逐笔按买入日升序且日期合法",
        all(str(tr[i]["d"]) <= str(tr[i + 1]["d"]) for i in range(len(tr) - 1))
        and all(len(str(t["d"])) == 8 and str(t["x"]) >= str(t["d"]) for t in tr))
    chk("★基准 单笔收益在合理区间（−50%~+100%）",
        all(-50.0 <= float(t["ret"]) <= 100.0 for t in tr),
        f"min={min(float(t['ret']) for t in tr):.2f}% max={max(float(t['ret']) for t in tr):.2f}%")
    chk("★基准 分年笔数之和 == 总笔数",
        sum(int(v.get("n", 0)) for v in (base.get("by_year") or {}).values()) == len(tr))
    chk("★基准 净额 < 毛额（成本口径真的扣了）",
        float(base.get("net_cum", 0)) < float(base.get("cum", 0)),
        f"毛 {base.get('cum')} 净 {base.get('net_cum')}")
    # ★ 2026-12-06 审计新增的两个可审计字段：缺口日 / 卖出退回收盘
    _m = base.get("meta") or {}
    chk("★基准 meta 含缺口与卖出回退计数（可审计，不得静默）",
        "index_missing" in _m and "exit_close_fallback" in _m,
        f"index_missing={(_m.get('index_missing') or {}).get('n')} "
        f"fallback={(_m.get('exit_close_fallback') or {}).get('n')}")

    chk("★每笔卖出均满足 T+1，首次收盘信号早于成交日",
        all(t["d"] <= str(t.get("exit_signal_date") or "") < t["x"] for t in tr))
    open_pos = base.get("open_positions") or []
    next_lots = tr[1:] + open_pos
    chk("★单仓仅在旧仓成交后换仓，允许同日开盘轮换",
        len(open_pos) <= 1 and all(old["x"] <= new["d"] for old,new in zip(tr, next_lots)))
    net_file = BASE.parent / "v7_nav.json"
    nav = json.loads(net_file.read_text(encoding="utf8")) if net_file.exists() else {}
    from config.fees import report_roundtrip_pct
    roundtrip = 1 - report_roundtrip_pct(base)/100
    closed_factor = prod(t["exit_px"]/t["entry_px"] * roundtrip for t in tr)
    open_factor = prod(p["mark_px"]/p["entry_px"] * sqrt(roundtrip) for p in open_pos)
    chk("★收盘净值与逐笔成交、期末浮盈及各边费用相符",
        nav.get("end") == _m.get("end")
        and abs(nav.get("net_cum_pct", float("inf")) - (closed_factor*open_factor - 1)*100) < .02)

    # ---------- 2) 基准参数 == config（改 config 必须重跑基准） ----------
    cfg = V7.as_backtest_args()
    bp = _m.get("params") or {}
    # ★ 2026-12-08 审计（D1）：`disable_sell_rules` 在 factorial 档案里被**重编码**——
    #   P01 的「板块三条」不是关掉，而是由 `sector_lost_bull_5_20_60` 取代；
    #   「大盘破 MA7」则由 profile 关闭。字面串不可直接比，改用下面的**卖点规则集语义比对**。
    _reencoded = {"disable_sell_rules"}
    diff = {k: (bp.get(k), v) for k, v in cfg.items()
            if k not in _reencoded and (k not in bp or bp[k] != v)}
    chk("★基准参数与 config.as_backtest_args() 逐项一致", not diff,
        f"不一致：{diff}" if diff else f"{len(cfg) - len(_reencoded)} 项")

    # ---------- 2b) 卖点规则集：config 声明的 vs 基准产物实际跑出来的 ----------
    #   这是「改 config 却忘了重跑基准」的真正判据：参数可以重编码，**规则集不能变**。
    _dis = {r.strip() for r in str(V7.DISABLE_SELL_RULES).split(",") if r.strip()}
    live_rules = set()
    if "market_break" not in _dis:
        live_rules.add("market_break")
    if int(V7.STOCK_EXIT_MA) == 7:
        live_rules.add("stock_break")            # B1：改回 MA7 时强制恢复
    else:
        live_rules.add(f"stock_break_ma{int(V7.STOCK_EXIT_MA)}")
    for _r in ("stock_dump", "sector_weak", "sector_dump", "sector_drop"):
        if _r not in _dis:
            live_rules.add(_r)
    if getattr(V7, "EXIT_STOCK_TREND_MA", ()):
        live_rules.add("stock_lost_bull")
    if getattr(V7, "EXIT_SECTOR_TREND_MA", ()):
        live_rules.add("sector_lost_bull")
    if float(getattr(V7, "P01_TRAIL_GIVE_PCT", 0) or 0) > 0:
        live_rules.add("trail_give")
    if int(getattr(V7, "P01_MAX_HOLD_DAYS", 0) or 0) > 0:
        live_rules.add("max_hold")

    def _norm(rule: str) -> str:
        """`stock_lost_bull_5_10_20` / `stock_lost_bull` 视为同一条（窗口由 config 定）。"""
        r = str(rule)
        for base in ("stock_lost_bull", "sector_lost_bull"):
            if r.startswith(base):
                return base
        return r

    base_rules = {_norm(r) for r in ((_m.get("research_exit_profile") or {}).get("active") or [])}
    _risk = ((_m.get("factorial_pair") or {}).get("risk") or {})
    if float(_risk.get("trail_give", 0) or 0) > 0:
        base_rules.add("trail_give")
    if int(_risk.get("max_hold", 0) or 0) > 0:
        base_rules.add("max_hold")
    chk("★基准实际卖点规则集 == config 声明的规则集（防「改 config 未重跑基准」）",
        base_rules == live_rules,
        f"仅基准有 {sorted(base_rules - live_rules)} / 仅 config 有 {sorted(live_rules - base_rules)}"
        if base_rules != live_rules else f"{len(live_rules)} 条")

    # ---------- 2c) 产物内部不得自相矛盾 ----------
    #   2026-12-08 审计（A2）：`meta.params` 曾是 argparse 值（max_hold=0/trail_give=0），
    #   而同一份产物的逐笔里 max_hold 出现 73 次 ⇒ 按 params 复现必错。
    if _risk:
        _bad = {k: (bp.get(k), _risk[k]) for k in ("stop_loss", "take_profit", "trail_give", "max_hold")
                if k in _risk and bp.get(k) != _risk[k]}
        chk("★基准 params 与 factorial_pair.risk 自洽（不得互相矛盾）", not _bad,
            f"矛盾：{_bad}" if _bad else "一致")
    chk("★基准 meta 含 alignment_study（买/卖规则集自描述）",
        bool(_m.get("alignment_study")),
        str((_m.get("alignment_study") or {}).get("entry")) or "缺失（旧产物，需重跑 repro_command）")

    # ---------- 3) 漏斗自校验 ----------
    fp = (FUNNEL_DIR / f"v7_funnel_{a.funnel}.json") if a.funnel else _latest_funnel()
    if fp and fp.exists():
        fn = json.loads(fp.read_text(encoding="utf-8"))
        ck = fn.get("check") or {}
        chk("★漏斗 自校验闭合（各层剔除 + 存活 == 全库）",
            bool(ck.get("ok")) and ck.get("accounted") == ck.get("universe"),
            f"{fp.name} accounted={ck.get('accounted')} universe={ck.get('universe')}")
        chk("★漏斗 各层都有保留条件文案（不写剔除原因）",
            all(s.get("label") for s in (fn.get("stages") or [])))
        chk("★漏斗 mode 合法（full / gate_blocked）",
            fn.get("mode") in ("full", "gate_blocked"), f"mode={fn.get('mode')}")
    else:
        chk("★漏斗 产物存在", False, "无 v7_funnel_*.json（先跑 quant_v7.py run）")

    # ---------- 4) 卖点优先级（纯函数，秒级） ----------
    from engine.v7_exit import ExitState, decide

    st = ExitState(code="T", close=9.0, pct=-3.0, ma7=10.0, ma_valid=7, entry=10.0,
                   amt=1e9, vma5=1e8, sec_ret=-0.05, sec_weak=3, sec_dump=True,
                   market_ok=False, market_close=3000.0, market_ma7=3050.0,
                   sent_score=99, stop_loss_pct=10.0)
    r = decide(st)
    # ★ 2026-12-08 审计（D2）：P01 关闭了「大盘破 MA7 全清」（DISABLE_SELL_RULES 含 market_break）
    #   ⇒ 原来那句「大盘破位最高优先级」在当前档案下**必然红**。改成按档案分支断言：
    #   开启时必须压过止损/情绪；关闭时必须**不因大盘产生卖点**（这才是 P01 的真实语义）。
    if "market_break" in _dis:
        chk("★卖点 大盘破 MA7 已关闭 ⇒ 不得产生 market_break（P01 口径）",
            r["rule"] != "market_break" and "market_break" not in (r.get("exit_rules") or []),
            r["rule"])
        st_mkt_only = ExitState(code="T", close=10.0, pct=0.0, ma7=10.0, ma_valid=7, entry=10.0,
                                amt=1e9, vma5=1e8, market_ok=False,
                                market_close=3000.0, market_ma7=3050.0, sent_score=50)
        chk("★卖点 仅大盘破位（无个股卖点）时持有", decide(st_mkt_only)["action"] == "hold")
    else:
        chk("★卖点 大盘破 MA7 最高优先级（且不被情绪抑制）",
            r["action"] == "sell" and r["rule"] == "market_break", r["rule"])
    st2 = ExitState(code="T", close=8.0, pct=-1.0, ma7=8.5, ma_valid=7, entry=10.0,
                    amt=1e9, vma5=1e8, market_ok=True, sent_score=99, stop_loss_pct=10.0)
    r2 = decide(st2)
    chk("★卖点 灾难止损优先于情绪抑制（浮亏 −20% ≤ −10%）",
        r2["action"] == "sell" and r2["rule"] == "stop_loss", r2["rule"])
    st3 = ExitState(code="T", close=9.0, pct=-1.0, ma7=10.0, ma_valid=7, entry=10.0,
                    amt=1e9, vma5=1e8, market_ok=True, sent_score=99, stop_loss_pct=0.0)
    r3 = decide(st3)
    chk("★卖点 情绪 >95 时常规卖点被抑制（强势日不下车）",
        r3["action"] == "hold" and r3["rule"] == "sentiment_hold", r3["rule"])
    st4 = ExitState(code="T", close=10.2, pct=1.0, ma7=10.0, ma_valid=7, entry=10.0,
                    amt=1e9, vma5=1e8, market_ok=True, sent_score=50)
    chk("★卖点 无触发时持有", decide(st4)["action"] == "hold")
    slow_only = ExitState(close=9., ma7=10., ma_valid=7, stock_exit_ma=8.,
                          stock_exit_ma_period=V7.STOCK_EXIT_MA, market_ok=True)
    fast_only = ExitState(close=9., ma7=8., ma_valid=7, stock_exit_ma=10.,
                          stock_exit_ma_period=V7.STOCK_EXIT_MA, market_ok=True)
    chk("★仅跌破旧 MA7 时持有，单独跌破现行 MA5 时标明卖点",
        decide(slow_only)["action"] == "hold" and decide(fast_only)["rule"] == "stock_break_ma5")

    print(f"\n合计 {N_PASS + N_FAIL} 项，通过 {N_PASS}，失败 {N_FAIL}")
    return 0 if N_FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
