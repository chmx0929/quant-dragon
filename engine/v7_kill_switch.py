# -*- coding: utf-8 -*-
"""P01 kill-switch 判定：L0 告警 / L1 停机 / L2 复审告警。

规则定稿见 `docs/P01_KILL_SWITCH.md`（2026-12-08）。**本模块只做判定，不改策略**：

  · L1 停机：账户日净净值自峰值回撤 ≥ `KILL_L1_DD`(40%) ⇒ 停止新开仓，持仓仍按既有卖点退出；
  · L0 告警：同上 ≥ `KILL_L0_DD`(30%) ⇒ 告警 + 人工复核（历史日净最大回撤 36.18%，会被触及）；
  · L2 复审：连续亏损 ≥ `KILL_L2_LOSSES`(6) 笔，或滚动 `KILL_L2_WINDOW`(20) 笔回撤 ≥ `KILL_L2_DD`(15%)
            ⇒ 顶格告警，**策略照跑**（实测触发点后面平均还涨 +42.56%，自动停手是自毁）。

口径（必须如实标注，docs §4）
-----------------------------
· 账户级回撤优先用**日净净值序列**（`reports/v7_nav.json` 的 `net_nav`）。实盘没有这份产物，
  退化为**已实现净值**：只按已平仓净收益累乘，**忽略持仓浮亏** ⇒ 系统性**低估**回撤，
  只能当**下限**，不能当「没到线就安全」。返回值里 `basis` 字段显式标明用了哪一种。
· 净收益用 `config/fees.py` 的 `buy_cash/sell_cash` 逐笔实算（含最低 5 元佣金、印花税、双边滑点），
  不用 `COST` 那个裸字面量。
· 台账 FIFO 配对，与 `scripts/v7_reconcile.py` 的持仓推导同一假设。
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

FILLS = ROOT / "data/live/v7_fills.jsonl"
POSITIONS = ROOT / "data/live/v7_positions.json"
# ★ 2026-12-09 踩坑：`reports/v7_nav.json` 是**回测**日净值（`src` 指向 v7_base_latest.json），
#   拿它算实盘账户回撤会直接误报 L0（实盘只平过 1 笔，却被算成 36.18% 回撤）。
#   ⇒ 实盘只认**前向账户/影子账户**产出的日净值，文件名必须显式带 live 语义。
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
    """FIFO 把 buy/sell 配对成已平仓批次（与 v7_reconcile 的持仓推导同假设）。"""
    book: dict[str, list[dict]] = defaultdict(list)
    out: list[dict] = []
    for f in sorted(fills, key=lambda x: (str(x.get("date") or ""), str(x.get("ts") or ""))):
        code = str(f.get("code") or "")
        shares = float(f.get("shares") or 0)
        price = float(f.get("price") or 0)
        if not code or shares <= 0 or price <= 0:
            continue
        if f.get("side") == "buy":
            book[code].append(dict(date=str(f["date"]), price=price, shares=shares))
        elif f.get("side") == "sell":
            remain = shares
            while remain > 1e-9 and book[code]:
                lot = book[code][0]
                take = min(lot["shares"], remain)
                out.append(dict(code=code, entry=lot["date"], exit=str(f["date"]),
                                entry_px=lot["price"], exit_px=price, shares=take))
                lot["shares"] -= take
                remain -= take
                if lot["shares"] <= 1e-9:
                    book[code].pop(0)
    return out


def net_pct(lot: dict) -> float:
    """逐笔净收益（%）= 卖出到手现金 / 买入占用现金 − 1。"""
    from config.fees import buy_cash, sell_cash
    cost = buy_cash(lot["entry_px"] * lot["shares"], lot["code"])
    proceeds = sell_cash(lot["exit_px"] * lot["shares"], lot["code"])
    return (proceeds / cost - 1.0) * 100 if cost > 0 else 0.0


def _max_drawdown(navs: list[float]) -> float:
    peak, dd = float("-inf"), 0.0
    for v in navs:
        peak = max(peak, v)
        if peak > 0:
            dd = max(dd, (peak - v) / peak)
    return dd * 100


def nav_series(rets: list[float]) -> list[float]:
    """净收益序列（%）→ 单位净值序列（起点 1.0）。"""
    nav, out = 1.0, []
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
    tail = navs[-window:] if len(navs) >= window else navs
    tail_dd = _max_drawdown(tail) if tail else 0.0
    # 当前净值相对**窗口内峰值**的回撤：这才是「现在有多难受」，而不是窗口内历史上最深的那次
    tail_peak = max(tail) if tail else 1.0
    now_dd = (tail_peak - navs[-1]) / tail_peak * 100 if navs and tail_peak > 0 else 0.0
    return dict(n=len(rets), account_dd=_max_drawdown(navs) if navs else 0.0,
                window_dd=tail_dd, window_now_dd=now_dd, window=window,
                loss_streak=streak, max_loss_streak=best,
                net_cum=(navs[-1] - 1.0) * 100 if navs else 0.0)


def open_pnl_pct(positions_path: Path, mkt: dict | None, as_of: str | None) -> float | None:
    """未平仓部分的浮动盈亏（%），按 as_of 当日收盘盯市。

    返回 None = **无法盯市**（无持仓文件 / 无行情 / 有票缺价）⇒ 调用方必须降级并标注低估。
    返回 0.0 = 确实空仓（可确认）。
    """
    p = Path(positions_path)
    if not p.exists() or mkt is None:
        return None
    try:
        rows = json.loads(p.read_text(encoding="utf-8")).get("positions") or []
    except (ValueError, OSError):
        return None
    if not rows:
        return 0.0
    days = [str(d) for d in mkt if as_of is None or str(d) <= str(as_of)]
    if not days:
        return None
    bar_date = max(days)
    total_cost = total_value = 0.0
    for row in rows:
        code = str(row.get("code") or "")
        shares = float(row.get("shares") or 0)
        entry = float(row.get("entry") or 0)
        bar = (mkt.get(bar_date) or {}).get(code)
        close = bar.get("close") if isinstance(bar, dict) else None
        if not code or shares <= 0 or entry <= 0 or not close:
            return None      # 任一只缺价 ⇒ 整体视为不可盯市，绝不部分相加
        total_cost += entry * shares
        total_value += float(close) * shares
    return (total_value / total_cost - 1.0) * 100 if total_cost > 0 else 0.0


def daily_net_drawdown(as_of: str | None = None) -> float | None:
    """日净净值自峰值回撤（%）；没有覆盖到 as_of 的日净值产物时返回 None。"""
    if not NAV.exists():
        return None
    try:
        d = json.loads(NAV.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    days, navs = d.get("days") or [], d.get("net_nav") or []
    if len(days) != len(navs) or not days:
        return None
    if as_of:
        keep = [v for day, v in zip(days, navs) if str(day) <= str(as_of)]
        if not keep or str(days[0]) > str(as_of):
            return None
        navs = keep
    return _max_drawdown([float(v) for v in navs])


def evaluate(*, fills_path: Path = FILLS, positions_path: Path = POSITIONS,
             as_of: str | None = None, mkt: dict | None = None) -> dict:
    """返回 {level, block_new, alerts, metrics, basis}。

    level: ok | L2 | L0 | L1（L1 最高）。block_new 只在 L1 为 True。
    mkt 传当日行情缓存时，未平仓部分会按收盘盯市；不传则账户回撤只含已实现（低估，已标注）。
    """
    from config import v7 as V7
    if not V7.KILL_SWITCH_ENABLED:
        return dict(level="ok", block_new=False, alerts=[], basis="disabled",
                    metrics=dict(n=0, account_dd=0.0, loss_streak=0))

    fills = _read_jsonl(Path(fills_path))
    lots = closed_lots(fills)
    rets = [net_pct(lot) for lot in lots]
    m = metrics_from_rets(rets)

    daily_dd = daily_net_drawdown(as_of)
    if daily_dd is not None:
        account_dd, basis = daily_dd, "daily_net_nav"
    else:
        # 没有实盘日净值：用「已实现净值 + 当前持仓浮盈亏」算自峰值回撤。
        # 仍缺的只是**历史持仓的逐日浮亏路径**，所以对历史最大回撤依旧偏乐观 ⇒ basis 如实标注。
        unrealized = open_pnl_pct(Path(positions_path), mkt, as_of)
        if unrealized is None:
            account_dd, basis = m["account_dd"], "realized_only"
        else:
            navs = nav_series(rets)
            if navs:
                navs[-1] *= 1.0 + unrealized / 100.0
            else:
                navs = [1.0 + unrealized / 100.0]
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
        alerts.append(f"L2 复审：已连续亏损 {m['loss_streak']} 笔（阈值 {V7.KILL_L2_LOSSES}）")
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
        lines.append(f"- 口径：已实现（{metrics.get('closed_lots')} 笔平仓）+ 当前持仓盯市浮盈亏；"
                     "历史持仓的逐日浮亏路径未还原 ⇒ 对历史极值仍偏乐观")
    elif metrics.get("basis") == "realized_only":
        lines.append(f"- 口径：**仅已实现**（{metrics.get('closed_lots')} 笔平仓），"
                     "持仓浮亏**未计入** ⇒ 回撤被低估，不可当作「安全」的证据")
    lines.append("- 处置见 `docs/P01_KILL_SWITCH.md` §3（冻结参数 → 核指纹 → 查三条硬指标 → 缩本金观察）")
    return lines
