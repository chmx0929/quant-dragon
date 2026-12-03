#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""策略失效监控（P1-1，README 长期遗留项）。

★ 2026-11-03 重写的原因
----------------------
原实现只看实盘台账（`pick_ledger.jsonl`），要求**已退出 ≥ 20 笔**才判。
但台账实测只有 **3 笔已平仓**（成交率 2.7%、平均 0.3 笔/天），
⇒ 门槛永远到不了 ⇒ 永远输出"样本不足，暂不判"、永远 exit 0。
**监控装了等于没装**——这是"名义上有、实际不触发"的典型。

现在改双通道：
  A. **模型通道（主）**：读最近一次回测产物的月度权益，算「滚动 12 个月年化」。
     依据：分年衰减 +67.76% → +37.48% → +7.54%；2026-11-03 样本外切分
     IS 年化 40.96% → OOS 4.86% ⇒ 必须有一个**不等实盘样本**就能判的指标。
  B. **实盘通道（辅）**：沿用原台账判据（≥20 笔才判），样本够了才说话。

阈值
----
`ROLL_ALERT = 15.0`（滚动 12 个月年化 %）。低于此值告警。
取 15% 的理由：无风险利率 ~2%、A股长期年化 ~7~8%，留一倍多安全垫；
定稿基线全窗口年化 27.89%，若滚动值掉到 15% 以下，说明**当前环境已显著弱于定稿期**。

退出码：0=健康/数据不足，4=告警（便于心跳与定时任务捕捉）。
用法：
    python scripts/strategy_health.py            # 读 LAST_RUN.json 指向的回测
    python scripts/strategy_health.py --from data/backtest/xxx.json
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEDGER = ROOT / "data" / "live" / "pick_ledger.jsonl"
LAST_RUN = ROOT / "data" / "backtest" / "LAST_RUN.json"
from config.strategy import MAX_POS  # noqa: E402
#: 当前策略的健康产物（由 `scripts/current_strategy_health.py` 生成）。
#: 存在时优先于 LAST_RUN：LAST_RUN 可能登记的是旧挂单几何，直接拿它判
#: “当前系统失效”会口径错配（2026-11-13 排查）。
CURRENT_HEALTH = ROOT / "artifacts" / "health_equity_current.json"

# 定稿基线（回测 tp6/stop12/120 + small，全窗口 20240102-20261027）
BASELINE_WIN = 71.2
BASELINE_AVG = 10.2
BASELINE_CAGR = 27.89

# 模型通道
ROLL_MONTHS = 12
ROLL_ALERT = 15.0            # 滚动 12 个月年化低于此值 ⇒ 告警

# 实盘通道
MIN_CLOSED = 20
ALERT_WIN = 50.0
ALERT_AVG = 2.0

#: 健康度定仓分档（2026-11-03 定稿，**单一事实源**；回测 `--health-scale` 直接 import 本表）。
#: 依据：OOS（20250701-20261027）基线年化 4.86% → 加本规则 9.60%，且样本内零影响；
#: 敏感性扫描 5 组阈值/窗口全部为正（+7.52%~+12.82%，基线 +6.44%）⇒ 结论不依赖具体阈值。
#:   滚动 12 个月年化 ≥15% → 20 仓（正常）
#:   10%~15%              → 12 仓
#:   0%~10%               →  6 仓
#:   <0%                   →  0 仓（暂停开新仓）
HEALTH_TIERS: tuple[tuple[float, int], ...] = (
    (15.0, 20), (10.0, 12), (0.0, 6), (float("-inf"), 0))


def position_cap(ann_pct: float | None) -> int | None:
    """按滚动年化给出**建议持仓上限**（只数）。None（数据不足）⇒ None，不臆断。"""
    if ann_pct is None:
        return None
    for thr, cap in HEALTH_TIERS:
        if ann_pct >= thr:
            return min(cap, MAX_POS)
    return min(HEALTH_TIERS[-1][1], MAX_POS)


def rolling_ann(monthly: list[list], months: int = ROLL_MONTHS) -> list[tuple[str, float]]:
    """按月度权益算滚动年化：[(末月日期, 年化%), ...]。

    monthly: [[YYYYMMDD, equity], ...]（升序）
    ★ 纯函数，便于单测：不做 I/O、不依赖全局状态。
    年化 = (末值/首值)^(12/间隔月数) - 1，用实际月数而非固定 12，避免首尾不齐失真。
    """
    out: list[tuple[str, float]] = []
    if len(monthly) <= months:
        return out
    for i in range(months, len(monthly)):
        v0 = monthly[i - months][1]
        v1 = monthly[i][1]
        if not v0 or v0 <= 0 or v1 <= 0:
            continue
        yrs = months / 12.0
        try:
            ann = ((v1 / v0) ** (1.0 / yrs) - 1.0) * 100.0
        except (OverflowError, ZeroDivisionError):
            continue
        out.append((str(monthly[i][0]), round(ann, 2)))
    return out


def _load_backtest(path: Path | None) -> tuple[dict | None, str]:
    """返回 (result_dict, 来源说明)。"""
    src = ""
    if path is None:
        if CURRENT_HEALTH.exists():
            path = CURRENT_HEALTH
            src = f"当前策略产物 {CURRENT_HEALTH.name}"
        elif LAST_RUN.exists():
            try:
                rec = json.loads(LAST_RUN.read_text(encoding="utf-8"))
            except (ValueError, OSError) as e:
                return None, f"LAST_RUN.json 不可读（{type(e).__name__}）"
            path = Path(rec.get("path") or "")
            src = f"LAST_RUN 登记于 {rec.get('at')}"
        else:
            return None, "无 CURRENT_HEALTH 且无 LAST_RUN.json"
    if not path.exists():
        return None, f"回测产物不存在：{path}"
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as e:
        return None, f"回测产物不可读（{type(e).__name__}）：{path}"
    if "equity_monthly" in d:
        res = d
    else:
        res = (d.get("results") or [{}])[0]
    return res, src or str(path)


def model_channel(path: Path | None) -> tuple[bool | None, str]:
    """模型通道。返回 (是否告警, 说明)；None = 数据不足无法判定。"""
    res, src = _load_backtest(path)
    if res is None:
        return None, f"模型通道跳过：{src}"
    monthly = res.get("equity_monthly") or []
    if len(monthly) <= ROLL_MONTHS:
        return None, (f"模型通道跳过：月度权益仅 {len(monthly)} 点，"
                      f"不足 {ROLL_MONTHS + 1} 点无法算滚动年化（回测窗口太短？）")
    ser = rolling_ann(monthly)
    if not ser:
        return None, "模型通道跳过：滚动序列为空"
    # ★ 2026-11-03：基准跑的**新鲜度**检查。
    #   当天实测事故：跑完 IS 子窗口后 LAST_RUN 指向它，监控读到"截至 20250630"
    #   的 +79.73% —— 局部窗口冒充全窗口，定仓建议会直接失真。
    #   ⇒ 这里对窗口末日做一次明确提示（不阻断，但必须看得见）。
    _end = str((res.get("window") or {}).get("end")
               or (res.get("dates") or [""])[-1] or "")
    _stale = ""
    if _end:
        try:
            _d0 = datetime.strptime(_end, "%Y%m%d").date()
            _age = (datetime.now().date() - _d0).days
            if _age > 30:
                _stale = f"｜⚠ 基准窗口止于 {_end}（落后 {_age} 天，建议重跑全窗口基准）"
        except ValueError:
            _stale = "｜⚠ 基准窗口日期不可解析"
    last_d, last_v = ser[-1]
    med = statistics.median(v for _, v in ser)
    lo = min(v for _, v in ser)
    _ytd = res.get("ytd_2026")
    _6m = res.get("last6m")
    _soft = ((_ytd is not None and _ytd < -5.0)
             or (_6m is not None and _6m < 0.0))
    flag = (last_v < ROLL_ALERT) or _soft
    _cap = position_cap(last_v)
    if _soft and _cap is not None and _cap > 12:
        _cap = 12
    _label = res.get("label") or "未标注策略"
    _win = res.get("window") or {}
    _period = (f"{_win.get('start')}~{_win.get('end')}"
               if _win.get("start") and _win.get("end") else "")
    msg = (f"策略 {_label}" + (f"｜区间 {_period}" if _period else "")
           + f"｜滚动 {ROLL_MONTHS} 个月年化 {last_v:+.2f}%（截至 {last_d}，"
           f"阈值 {ROLL_ALERT:.0f}%）"
           f"｜序列中位 {med:+.2f}% / 最低 {lo:+.2f}%｜旧基线全窗口 {BASELINE_CAGR:+.2f}%"
           f"｜**建议持仓上限 {_cap} 只**"
           + ("  ⚠ **低于阈值，疑似失效**" if last_v < ROLL_ALERT
              else ("  ⚠ **12M 达标但近期走弱**" if _soft else "  ✓ 正常"))
           + (f"｜2026 YTD {_ytd:+.2f}% / 近6M {_6m:+.2f}%"
              if _ytd is not None and _6m is not None else "")
           + _stale
           + (f"（{src}）" if src else ""))
    return flag, msg


def live_channel() -> tuple[bool | None, str]:
    """实盘通道（原逻辑）。返回 (是否告警, 说明)；None = 样本不足。"""
    if not LEDGER.exists():
        return None, f"实盘通道跳过：无台账 {LEDGER}"
    rows = []
    for line in LEDGER.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    closed = [r for r in rows if r.get("exit_px") is not None and r.get("ret") is not None]
    if len(closed) < MIN_CLOSED:
        return None, (f"实盘通道跳过：已退出 {len(closed)} 笔 < {MIN_CLOSED}"
                      f"（防小样本误报；这也是原实现永远不触发的原因）")
    rets = [r["ret"] for r in closed]
    win = sum(1 for x in rets if x > 0) / len(rets) * 100
    avg = statistics.fmean(rets)
    flag = win < ALERT_WIN or avg < ALERT_AVG
    return flag, (f"实盘 {len(closed)} 笔：胜率 {win:.1f}%（基线 {BASELINE_WIN}%）/"
                  f"单笔均 {avg:+.2f}%（基线 {BASELINE_AVG:+.1f}%）"
                  + ("  ⚠ **偏离基线**" if flag else "  ✓ 正常"))


def main() -> int:
    ap = argparse.ArgumentParser(description="策略失效监控（模型 + 实盘双通道）")
    ap.add_argument("--from", dest="src", default=None,
                    help="指定回测产物 JSON（默认读 data/backtest/LAST_RUN.json 的登记）")
    ap.add_argument("--quiet", action="store_true", help="只输出一行结论（供管线嵌入）")
    a = ap.parse_args()

    flags: list[bool] = []
    msgs: list[str] = []
    for fn, label in ((lambda: model_channel(Path(a.src) if a.src else None), "模型"),
                      (live_channel, "实盘")):
        try:
            flag, msg = fn()
        except Exception as e:  # noqa: BLE001
            print(f"[health] {label}通道异常（{type(e).__name__}）：{e}", file=sys.stderr)
            continue
        msgs.append(f"[health][{label}] {msg}")
        if flag is not None:
            flags.append(flag)

    lines = msgs if not a.quiet else [m for m in msgs if "⚠" in m or "✓" in m]
    for m in lines:
        print(m, file=sys.stderr)
    alert = any(flags)
    if a.quiet:
        # 管线嵌入用：只打一行，便于被 pick 报告捕获
        print("策略健康：" + ("⚠ 告警" if alert else "✓ 正常"))
    return 4 if alert else 0


if __name__ == "__main__":
    sys.exit(main())
