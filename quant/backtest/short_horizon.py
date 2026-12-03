"""1–3 日研究引擎：收盘出信号，下一开盘买入，入场 h 日后开盘退出。

所有下单预算来自上一收盘；当日卖出款不资助同一开盘的买单。
涨停开盘不买、跌停开盘不卖（即使后来打开也不假设成交）。
历史成分与除权信息不完整，结果仅用于研究，不构成可部署的策略证据。
"""
from __future__ import annotations

import math
from collections import Counter, deque
from dataclasses import asdict, dataclass
from decimal import Decimal, ROUND_HALF_UP

from config import fees
from config.settings import MAIN_BOARD_PREFIX
from quant.screen.sampling import stable_sample
from scripts.backtest_ab_tx import la_check


@dataclass(frozen=True)
class ShortConfig:
    """1–3 日持有回测的冻结参数（frozen ⇒ 窗口内不可能被就地改写）。

    `hold_days` 1~3 是短线生产口径；10~120 只允许用于**研究扫描**
    （如价值族持有期试验，见 scripts/backtest_value_hold.py），不得混入生产推送。
    「持有 N 日」与「挂单几何」仍是两套口径，报告里必须分开写。
    """

    hold_days: int = 2
    capital: float = 1_000_000.0
    max_positions: int = 10
    per_theme: int = 1
    capacity: float = 0.01
    extra_slippage_bps: float = 0.0
    stop_pct: float = 0.0          # 0=不设；8=入场价 −8% 保护止损（盘中 low 触发）
    exit_mode: str = "open"        # open=第 N 日开盘卖；close=第 N 日收盘卖
    same_day_reentry: bool = False  # 当日开盘卖出后是否允许用回款/空出的仓位再入场（研究口径）
    forced_exit_dates: tuple[str, ...] = ()  # 这些交易日开盘强制退出（研究口径，如 regime 关闭）

    def __post_init__(self):
        """参数校验（构造即报错，不允许非法几何静默跑完再给出结论）。"""
        if not (1 <= self.hold_days <= 120):
            raise ValueError("hold_days 只允许 1~120；1 表示入场后下一交易日退出")
        if self.exit_mode not in ("open", "close"):
            raise ValueError("exit_mode 只允许 open/close")
        if (not math.isfinite(self.capital) or self.capital <= 0 or
                self.max_positions <= 0 or self.per_theme <= 0 or
                not math.isfinite(self.capacity) or not 0 < self.capacity <= 1 or
                not math.isfinite(self.extra_slippage_bps) or self.extra_slippage_bps < 0 or
                not math.isfinite(self.stop_pct) or not 0 <= self.stop_pct <= 30):
            raise ValueError("本金/仓位/容量/滑点/止损参数无效")


def valid_bar(row: dict | None) -> bool:
    """一行日线是否可用于计算：OHLC/pre_close 均为**有限正数**且 OHLC 关系自洽。

    ★ 不能用 `row['close'] > 0` 这类单一判据：复权/接口异常会出现 high<low、
      或 NaN 通过比较（NaN 的所有比较都是 False ⇒ `c>0` 恰好挡住，但 `min/max` 不挡）。
    """
    if not row:
        return False
    try:
        o, h, lo, c, pc = (float(row[k]) for k in
                           ("open", "high", "low", "close", "pre_close"))
        return (all(math.isfinite(v) and v > 0 for v in (o, h, lo, c, pc))
                and lo <= min(o, c) <= max(o, c) <= h)
    except (KeyError, TypeError, ValueError):
        return False


def limit_price(pre_close: float, up: bool) -> float:
    """主板普通股票 ±10%，按分四舍五入；不适用于历史 ST/新股无涨跌幅日。"""
    return float((Decimal(str(pre_close)) * Decimal("1.1" if up else "0.9"))
                 .quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def valid_open(row: dict | None) -> bool:
    """开盘价是否可用于撮合（只校验 `open`/`pre_close` 为正且有限）。

    与 `valid_bar` 的区别：撮合只看开盘，允许当日其它字段缺失（停牌半日等）。
    """
    return bool(row) and all(isinstance(row.get(k), (int, float)) and
                            math.isfinite(row[k]) and row[k] > 0
                            for k in ("open", "pre_close"))


def build_signals(days: list[str], market: dict, limits: dict,
                  members: dict, min_limit: int = 3) -> tuple[dict, dict]:
    """复用低吸七条规则；逐日只读已发生的行情，每题材抽取一只。"""
    themes = {th: set(cs) for th, cs in sorted(members.items())}
    codes = sorted(c for c in set().union(*themes.values())
                   if c.split(".")[0][:3] in MAIN_BOARD_PREFIX)
    history = {c: (deque(maxlen=21), deque(maxlen=21)) for c in codes}
    total_price: dict[str, float] = {}
    signals, counts = {}, Counter()
    for i, day in enumerate(days):
        quotes = market[day]
        eligible = set()
        for code in codes:
            row = quotes.get(code)
            amounts, closes = history[code]
            if not valid_bar(row):
                amounts.clear()
                closes.clear()
                counts["missing_or_invalid_bar"] += 1
                continue
            # point-in-time 总收益价格链，避免跨除权直接比原始价格形成假反转。
            p = total_price.get(code, row["pre_close"]) * row["close"] / row["pre_close"]
            total_price[code] = p
            amounts.append(row.get("amount", 0))
            closes.append(p)
            vals = [row.get(k) for k in ("pct_chg", "circ_mv", "amount", "turnover_rate")]
            if any(v is None or not math.isfinite(v) for v in vals):
                counts["missing_signal_fields"] += 1
                continue
            why = la_check(vals[0], vals[1] / 1e4, vals[2] / 1e5, vals[3],
                           list(amounts), list(closes), len(closes) - 1)
            if not why:
                eligible.add(code)
        todays_limits = set(limits.get(day, ()))
        picked = {}
        for theme, universe in themes.items():
            if len(universe & todays_limits) < min_limit:
                continue
            for code in stable_sample(eligible & universe - todays_limits, 1):
                # 一票多题材仅分配到一个确定的主题材，避免重复持仓。
                picked.setdefault(code, {"code": code, "theme": theme,
                                         "signal_date": day,
                                         "amount_yuan": quotes[code]["amount"] * 1000})
        if picked:
            signals[i] = [picked[c] for c in sorted(picked)]
    counts["signals"] = sum(map(len, signals.values()))
    counts["signal_days"] = len(signals)
    return signals, dict(counts)


def _cost(notional: float, code: str, cfg: ShortConfig, buy: bool) -> float:
    """单边交易成本（含税费 + 额外滑点）：买入加、卖出减。

    `extra_slippage_bps` 以**万分之**为单位加成 —— 这是情景假设，不是成交事实，
    报告里必须与「默认 0 滑点」的口径并列写清。
    """
    extra = notional * cfg.extra_slippage_bps / 10000
    return fees.buy_cash(notional, code) + extra if buy else fees.sell_cash(notional, code) - extra


def affordable_shares(budget: float, price: float, code: str, cfg: ShortConfig) -> int:
    """给定预算能买的**整手**股数（已扣买入成本；买不起 1 手返回 0）。

    ★ 必须「含成本」反解：先按不含费算手数，再逐手回退直到总成本 ≤ 预算，
      否则回测会给出实盘下不出来的仓位。
    """
    shares = max(0, math.floor(budget / price / 100) * 100)
    while shares and _cost(shares * price, code, cfg, True) > budget:
        shares -= 100
    return shares


def summarize(equity: list[float], capital: float, trades: list[dict]) -> dict:
    """汇总资金曲线与逐笔结果：总收益 / 最大回撤 / 笔数 / 胜率 / 均笔收益 / 均持有天数。

    ★ 无成交时 `win_pct` / `mean_*` 返回 **None** 而非 0 —— 0 会被下游当成「胜率 0%」
      参与排序，None 才能被正确识别为「这一组没做单」。
    """
    peak, dd = capital, 0.0
    for value in equity:
        peak = max(peak, value)
        dd = max(dd, (peak - value) / peak * 100)
    ret = ((equity[-1] if equity else capital) / capital - 1) * 100
    return {"return_pct": round(ret, 4), "max_drawdown_pct": round(dd, 4),
            "n_trades": len(trades),
            "win_pct": round(100 * sum(t["ret"] > 0 for t in trades) / len(trades), 2) if trades else None,
            "mean_trade_pct": round(100 * sum(t["ret"] for t in trades) / len(trades), 4) if trades else None,
            "mean_hold_days": round(sum(t["hold_days"] for t in trades) / len(trades), 2) if trades else None}


def simulate(days: list[str], market: dict, signals: dict, cfg: ShortConfig,
             start: int = 0, end: int | None = None) -> dict:
    """窗口 [start,end) 从现金启动；窗口前信号不进入，尾部不强平不可卖持仓。"""
    end = len(days) if end is None else end
    if not 0 <= start < end <= len(days):
        raise ValueError("无效模拟窗口")
    cash = cfg.capital
    positions: dict[str, dict] = {}
    forced = set(cfg.forced_exit_dates)
    curve, trades = [], []
    rejects = Counter()
    for i in range(start, end):
        quotes = market[days[i]]
        # 在开盘前确定预算和可用仓位；同一开盘的卖出款不会被提前重复使用。
        opening_cash = cash
        prior_equity = cash + sum(p["shares"] * p["mark"] for p in positions.values())
        slots = max(0, cfg.max_positions - len(positions))
        prior_themes = Counter(p["theme"] for p in positions.values())
        prior_codes = set(positions)
        def _sell(code: str, pos: dict, price: float, idx: int, reason: str) -> None:
            nonlocal cash
            proceeds = _cost(pos["shares"] * price, code, cfg, False)
            cash += proceeds
            trades.append({"code": code, "theme": pos["theme"],
                           "signal_date": pos["signal_date"], "entry_idx": pos["entry_idx"],
                           "exit_idx": idx, "entry_date": days[pos["entry_idx"]],
                           "exit_date": days[idx], "hold_days": idx - pos["entry_idx"],
                           "entry_price": pos["entry_price"], "exit_price": price,
                           "exit_reason": reason,
                           "cost": pos["cost"], "proceeds": proceeds,
                           "ret": proceeds / pos["cost"] - 1})
            del positions[code]

        for code, pos in list(positions.items()):
            row = quotes.get(code)
            if not valid_open(row):
                rejects["held_missing_bar"] += 1
                continue
            # 无公司行动明细：以 pre_close 桥接总收益，等效再投资，单列计数披露。
            # 不把除权价格缺口误算成策略亏损；这不是实际到账股息/股份的模拟。
            if abs(pos["mark"] - row["pre_close"]) > 0.011:
                pos["shares"] *= pos["mark"] / row["pre_close"]
                rejects["synthetic_corporate_action"] += 1
            pos["mark"] = row["pre_close"]
            limit_down = limit_price(row["pre_close"], False)
            # 止损优先于到期：盘中 low 触发；跳空按开盘价，不在止损价上幻想成交。
            if cfg.stop_pct > 0 and i > pos["entry_idx"]:
                stop_px = pos["entry_price"] * (1 - cfg.stop_pct / 100)
                low = row.get("low")
                if isinstance(low, (int, float)) and low <= stop_px:
                    if row["open"] <= limit_down + 1e-8:
                        rejects["exit_limit_down"] += 1
                        continue
                    _sell(code, pos, min(float(row["open"]), stop_px), i, "stop")
                    continue
            if days[i] in forced:
                if row["open"] <= limit_down + 1e-8:
                    rejects["exit_limit_down"] += 1
                    continue
                _sell(code, pos, float(row["open"]), i, "forced_exit")
                continue
            if i < pos["entry_idx"] + cfg.hold_days:
                continue
            if cfg.exit_mode == "close":
                close = row.get("close")
                if not isinstance(close, (int, float)) or not math.isfinite(close):
                    rejects["held_missing_bar"] += 1
                    continue
                _sell(code, pos, float(close), i, "time_close")
            else:
                if row["open"] <= limit_down + 1e-8:
                    rejects["exit_limit_down"] += 1
                    continue
                _sell(code, pos, float(row["open"]), i, "time_open")
        if cfg.same_day_reentry:
            opening_cash = cash
            slots = max(0, cfg.max_positions - len(positions))
            prior_themes = Counter(p["theme"] for p in positions.values())
            prior_codes = set(positions)
        # 预留完整退出期，避免靠末日新增持仓的未实现收益比较期限。
        if i > start and i + cfg.hold_days < end and slots:
            candidates = {s["code"]: s for s in signals.get(i - 1, [])
                          if s["code"] not in prior_codes and
                          prior_themes[s["theme"]] < cfg.per_theme}
            for code in stable_sample(candidates, slots):
                signal = candidates[code]
                if prior_themes[signal["theme"]] >= cfg.per_theme:
                    continue
                row = quotes.get(code)
                # 入场判据只读取开盘可见的 open/pre_close；不以当日成交额/高低收盘筛票。
                if not valid_open(row):
                    rejects["entry_missing_open"] += 1
                    continue
                if row["open"] >= limit_price(row["pre_close"], True) - 1e-8:
                    rejects["entry_limit_up"] += 1
                    continue
                budget = min(opening_cash, cash, prior_equity / cfg.max_positions,
                             signal["amount_yuan"] * cfg.capacity)
                shares = affordable_shares(budget, row["open"], code, cfg)
                if shares <= 0:
                    rejects["cash_or_capacity"] += 1
                    continue
                cost = _cost(shares * row["open"], code, cfg, True)
                cash -= cost
                opening_cash -= cost
                prior_themes[signal["theme"]] += 1
                positions[code] = {**signal, "entry_idx": i, "entry_price": row["open"],
                                   "shares": shares, "cost": cost, "mark": row["open"]}
        # 日终估值；缺数据时保留最近已知价并记录，不回退到入场价。
        for code, pos in positions.items():
            row = quotes.get(code)
            if valid_bar(row):
                pos["mark"] = row["close"]
            else:
                rejects["missing_close_mark"] += 1
        curve.append(cash + sum(p["shares"] * p["mark"] for p in positions.values()))
    return {"config": asdict(cfg), "period": [days[start], days[end - 1]],
            **summarize(curve, cfg.capital, trades), "equity_curve": curve,
            "dates": days[start:end], "trades": trades, "rejects": dict(rejects),
            "cash": cash, "open_positions": list(positions.values()),
            "unresolved_positions": len(positions)}


def select_training(results: list[dict], min_trades: int, max_drawdown: float) -> dict | None:
    """费用后收益为正、样本量和回撤过线才选择，否则持有现金。"""
    good = [r for r in results if r["n_trades"] >= min_trades
            and r["return_pct"] > 0 and r["max_drawdown_pct"] <= max_drawdown
            and not r["unresolved_positions"]]
    return min(good, key=lambda r: (-r["return_pct"], r["max_drawdown_pct"],
                                    r["config"]["hold_days"])) if good else None
