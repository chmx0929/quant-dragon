# -*- coding: utf-8 -*-
"""P01 账户风控，只返回判定。新仓计划由 scripts/quant_v7.py 的 entry_plan 生成。

L1 为账户历史最大回撤 ≥ 40%，阻止新开仓和换入，已有持仓仍按原卖点退出。
L0 为账户历史最大回撤 ≥ 30% 的告警。L2 在连续 6 个已平周期净收益 ≤ 0，或当前净值
较最近 20 个已平周期内峰值回撤 ≥ 15% 时告警。仅 L1 设置 block_new，阈值见 config/v7.py。

账户回撤优先取覆盖判定日的实盘日净值，含初始净值 1。缺失时按截至该日的成交台账，
以 config/fees.py 逐次估费，每个完整持仓周期计一笔。能取得当日价格时追加未平周期
的已卖净回款和余股市值。估算无法还原过往每日浮动，basis 指明来源，详见 docs/P01_KILL_SWITCH.md。
"""
from __future__ import annotations

import json
from math import isfinite
from pathlib import Path

from engine.v7_ledger import replay_fills

ROOT = Path(__file__).resolve().parents[1]

FILLS = ROOT / "data/live/v7_fills.jsonl"
POSITIONS = ROOT / "data/live/v7_positions.json"
# 仅接受实盘净值。v7_nav.json 是历史回测，影子账户也是独立模拟，两者都不能用于实盘停机判断。
NAV = ROOT / "reports/v7_nav_live.json"


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def closed_lots(fills: list[dict]) -> list[dict]:
    """与对账及成交明细共享 T+1 校验，部分成交不拆成多笔满仓复利。"""
    _, closed, errors = replay_fills(fills)
    if errors:
        raise ValueError(errors[0]["detail"])
    return [dict(code=t["code"], entry=t["entry_date"], exit=t["exit_date"],
                 entry_px=t["entry"], exit_px=t["exit"], shares=t["shares"],
                 cash_in=t["cash_in"], cash_out=t["cash_out"]) for t in closed]


def net_pct(lot: dict) -> float:
    """一笔完整持仓的净收益，按各次成交金额分别估费。"""
    return (lot["cash_out"] / lot["cash_in"] - 1.0) * 100


def _max_drawdown(navs: list[float]) -> float:
    peak, dd = float("-inf"), 0.0
    for v in navs:
        peak = max(peak, v)
        if peak > 0:
            dd = max(dd, (peak - v) / peak)
    return dd * 100


def nav_series(rets: list[float]) -> list[float]:
    """净收益序列（%）→ 单位净值序列（起点 1.0）。"""
    nav, out = 1.0, [1.0]
    for r in rets:
        nav *= 1.0 + r / 100.0
        out.append(nav)
    return out


def metrics_from_rets(rets: list[float]) -> dict:
    """纯笔级指标：账户自峰值回撤、当前连亏、历史最大连亏、滚动窗口回撤。"""
    from config import v7 as V7
    navs = nav_series(rets)
    streak = 0
    for r in reversed(rets):
        if r <= 0:
            streak += 1
        else:
            break
    best = cur = 0
    for r in rets:
        if r <= 0:
            cur += 1
            best = max(best, cur)
        else:
            cur = 0
    window = V7.KILL_L2_WINDOW
    tail = navs[-(window + 1):]  # N 笔收益对应 N+1 个净值点
    tail_dd = _max_drawdown(tail) if tail else 0.0
    # 当前净值相对**窗口内峰值**的回撤：这才是「现在有多难受」，而不是窗口内历史上最深的那次
    tail_peak = max(tail) if tail else 1.0
    now_dd = (tail_peak - navs[-1]) / tail_peak * 100 if navs and tail_peak > 0 else 0.0
    return dict(n=len(rets), account_dd=_max_drawdown(navs) if navs else 0.0,
                window_dd=tail_dd, window_now_dd=now_dd, window=window,
                loss_streak=streak, max_loss_streak=best,
                net_cum=(navs[-1] - 1.0) * 100 if navs else 0.0)


def open_pnl_pct(positions_path: Path, mkt: dict | None, as_of: str | None, *,
                 ledger_positions: list[dict] | None = None) -> float | None:
    """未平仓持仓周期收益（%），按 as_of 当日收盘盯市。

    有流水时按已卖净回款加余股市值除以整轮累计买入成本，不预扣未来卖出费用。
    无流水时保留人工持仓文件中的买入均价估算。缺行情或缺持仓记录时返回 None。
    返回 0.0 = 确实空仓（可确认）。
    """
    if mkt is None:
        return None
    rows = ledger_positions
    if rows is None:
        try:
            rows = json.loads(Path(positions_path).read_text(encoding="utf-8")).get("positions") or []
        except (ValueError, OSError):
            return None
    if not rows:
        return 0.0
    days = [str(d) for d in mkt if as_of is None or str(d) <= str(as_of)]
    if not days:
        return None
    bar_date = max(days)
    if as_of and bar_date != as_of:
        return None
    total_cost = total_value = 0.0
    for row in rows:
        code = str(row.get("code") or "")
        shares = float(row.get("shares") or 0)
        entry = float(row.get("entry") or 0)
        bar = (mkt.get(bar_date) or {}).get(code)
        close = bar.get("close") if isinstance(bar, dict) else None
        if (not code or close is None or any(not isfinite(v) or v <= 0 for v in (entry, shares, close))
                or (as_of and str(row.get("entry_date") or "") > as_of)):
            return None      # 任一只缺价 ⇒ 整体视为不可盯市，绝不部分相加
        total_cost += row["cash_in"] if ledger_positions is not None else entry * shares
        total_value += float(close) * shares
        if ledger_positions is not None:
            total_value += row["cash_out"]
    return (total_value / total_cost - 1.0) * 100 if total_cost > 0 else 0.0


def daily_net_drawdown(as_of: str | None = None) -> float | None:
    """截至判定日的实盘日净值最大回撤（%）；没有覆盖到 as_of 的日净值产物时返回 None。"""
    if not NAV.exists():
        return None
    try:
        d = json.loads(NAV.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    days, navs = d.get("days") or [], d.get("net_nav") or []
    if len(days) != len(navs) or not days:
        return None
    if days != sorted(set(days)) or (as_of and as_of not in days):
        return None
    try:
        values = [float(v) for day, v in zip(days, navs) if not as_of or day <= as_of]
    except (TypeError, ValueError):
        return None
    if any(not isfinite(v) or v < 0 for v in values):
        return None
    return _max_drawdown([1.0, *values])


def evaluate(*, fills_path: Path = FILLS, positions_path: Path = POSITIONS,
             as_of: str | None = None, mkt: dict | None = None) -> dict:
    """返回 {level, block_new, alerts, metrics, basis}。

    level: ok | L2 | L0 | L1（L1 最高）。block_new 只在 L1 为 True。
    缺少实盘净值时，传入当日行情缓存可以追加未平周期的收盘估值。缺行情则仅计完整平仓周期。
    """
    from config import v7 as V7
    if not V7.KILL_SWITCH_ENABLED:
        return dict(level="ok", block_new=False, alerts=[], basis="disabled",
                    metrics=dict(n=0, account_dd=0.0, loss_streak=0))

    fills = _read_jsonl(Path(fills_path))
    positions, lots, errors = replay_fills(
        [r for r in fills if not as_of or str(r["date"]) <= as_of], include_cycle_cash=True)
    if errors:
        raise ValueError(errors[0]["detail"])
    rets = [net_pct(lot) for lot in lots]
    m = metrics_from_rets(rets)

    daily_dd = daily_net_drawdown(as_of)
    if daily_dd is not None:
        account_dd, basis = daily_dd, "daily_net_nav"
    else:
        # 仅使用截至判定日的流水重建周期，避免最新持仓文件提前扣掉以后的卖出。
        open_return = open_pnl_pct(Path(positions_path), mkt, as_of,
                                   ledger_positions=positions if fills else None)
        if open_return is None:
            account_dd, basis = m["account_dd"], "realized_only"
        else:
            navs = nav_series(rets)
            navs.append(navs[-1] * (1.0 + open_return / 100.0))
            account_dd, basis = _max_drawdown(navs), "realized_plus_open"

    alerts: list[str] = []
    level = "ok"
    if account_dd >= V7.KILL_L1_DD:
        level = "L1"
        alerts.append(f"L1 停机：账户回撤 {account_dd:.2f}% ≥ {V7.KILL_L1_DD:.0f}% ⇒ 停止新开仓")
    elif account_dd >= V7.KILL_L0_DD:
        level = "L0"
        alerts.append(f"L0 告警：账户回撤 {account_dd:.2f}% ≥ {V7.KILL_L0_DD:.0f}% ⇒ 人工复核")
    if m["loss_streak"] >= V7.KILL_L2_LOSSES:
        level = level if level != "ok" else "L2"
        alerts.append(f"L2 复审：连续 {m['loss_streak']} 个已平周期净收益 ≤ 0（阈值 {V7.KILL_L2_LOSSES}）")
    if m["window_now_dd"] >= V7.KILL_L2_DD:
        level = level if level != "ok" else "L2"
        alerts.append(f"L2 复审：最近 {m['window']} 笔自窗口峰值回撤 {m['window_now_dd']:.2f}% "
                      f"≥ {V7.KILL_L2_DD:.0f}%")

    m.update(account_dd=account_dd, daily_dd=daily_dd, basis=basis,
             closed_lots=m["n"], alerts=alerts, level=level)
    return dict(level=level, block_new=(level == "L1"), alerts=alerts, metrics=m, basis=basis)


def render(alerts: list[str], metrics: dict) -> list[str]:
    """推送用的顶格告警行（无告警时返回空列表）。"""
    if not alerts:
        return []
    lines = ["## 🛑 Kill-Switch 告警", ""]
    lines += [f"- **{a}**" for a in alerts]
    if metrics.get("basis") == "realized_plus_open":
        lines.append(f"- 已计 {metrics.get('closed_lots')} 笔完整平仓及未平周期盯市收益。"
                     "缺少历史持仓期间的逐日估值，历史最大回撤可能被低估")
    elif metrics.get("basis") == "realized_only":
        lines.append(f"- **仅计 {metrics.get('closed_lots')} 笔完整平仓**。"
                     "未平周期内的部分卖出与余股均未计入，回撤可能被低估")
    lines.append("- 处置见 `docs/P01_KILL_SWITCH.md` §3（冻结参数 → 核指纹 → 查三条硬指标 → 缩本金观察）")
    return lines
