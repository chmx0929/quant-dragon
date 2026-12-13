"""收盘后更新两组隔离的前向模拟账户。委托只读取当时已经冻结的收盘信号。

组名 train_net 沿用历史键，实际采用当日冻结档案。stock_bull_7_28_56 另加均线过滤。
两组与实盘账户独立，估值不能用于实盘停机。
"""
from __future__ import annotations

import json
from copy import deepcopy
from math import isfinite, sqrt
from pathlib import Path

from filelock import FileLock

from config import v7 as V7
from config.fees import round_trip_pct
from engine.v7_execution import PriceScale, high_open_blocked, trade_price
from engine.v7_exit import quote_price
from engine.v7_limits import DailyPriceBounds
from engine.v7_universe import eligible, load_master, stock_name
from online.p01.exit_v7 import _atomic_json, judge


ROOT = Path(__file__).resolve().parents[2]
GROUPS = ("train_net", "stock_bull_7_28_56")
INITIAL = 1_000_000.0


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _initial():
    return dict(cash=INITIAL, position=None, next_buy=None, peak=INITIAL,
                max_drawdown_pct=0., wins=0, closed=0)


def _archive_epoch(folder, prior, profile=None):
    """把一段已结束的前向账户整段留痕，供跨档案对照；账号文件本身不回改。"""
    profile = profile or prior.get("rule_profile") or "unknown"
    target = Path(folder) / "_epochs" / f"{profile}_{prior['date']}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        _atomic_json(target, prior)
    return target


def _basis(market, lot):
    # 每份前复权缓存可能采用不同的复权锚。盈亏用同一份缓存中的两个价格相除。
    entry = quote_price(market.get(lot["entry_date"], {}).get(lot["code"]), "open")
    if not isfinite(entry):
        raise ValueError(f"{lot['code']} 缺少买入日 {lot['entry_date']} 的可比开盘价")
    return entry


def _opening(group, day, market, fill, side_factor):
    lot = group["position"]
    order = group.pop("next_buy")
    events = group["events"] = []
    if lot and lot.get("exit_signal_date"):
        if day <= max(lot["exit_signal_date"], lot["entry_date"]):
            raise ValueError("卖单须在买入日和触发日之后撮合")
        px, raw, reason = fill(lot["code"], day, "sell")
        if px is None:
            events.append(dict(action="sell_pending", code=lot["code"], reason=reason))
        else:
            proceeds = lot["invested"] * side_factor**2 * px / _basis(market, lot)
            pnl = proceeds - lot["invested"]
            group["cash"] += proceeds
            group["closed"] += 1
            group["wins"] += int(pnl > 0)
            group["position"] = None
            events.append(dict(action="sell", code=lot["code"], raw_open=raw, net_pnl=pnl,
                               entry_date=lot["entry_date"], exit_signal_date=lot["exit_signal_date"],
                               exit_rules=lot["exit_rules"]))
    if order is None:
        return
    code = order["code"]
    if lot:
        events.append(dict(action="buy_cancel", code=code, reason="资金在竞价前尚被原持仓占用"))
        return
    px, raw, reason = fill(code, day, "buy")
    # 旧档案在无参考价的测试/自定义撮合器中仍按冻结价核验。正式撮合已按当日参考价重算。
    ref = (market[day].get(code) or {}).get("pre_close")
    if px is None or (not ref and raw >= order["abort_open_above"]):
        events.append(dict(action="buy_cancel", code=code, reason=reason or "达到高开放弃价"))
        return
    invested = group["cash"]
    group["position"] = dict(code=code, name=order.get("name", code), sector=order["sector"],
                             entry_date=day, entry_raw=raw, invested=invested,
                             marked_value=invested * side_factor, mark_date=day,
                             exit_signal_date=None, exit_rules=[])
    group["cash"] = 0.
    events.append(dict(action="buy", code=code, raw_open=raw, signal_date=order["signal_date"]))


def _close(groups, day, signals, market, cache, side_factor):
    positions, lots = [], []
    for group in groups.values():
        lot = group["position"]
        if lot:
            entry = _basis(market, lot)
            close = quote_price(market[day].get(lot["code"]))
            if isfinite(close):
                lot["marked_value"] = lot["invested"] * side_factor * close / entry
                lot["mark_date"] = day
            if not lot["exit_signal_date"]:
                positions.append({**lot, "entry": entry})
                lots.append(lot)
    if positions:
        result = judge(day, positions, cache, use_tushare=False, market=market)
        if result.get("error") or result.get("market", {}).get("ok") is None:
            raise ValueError(f"{day} 持仓卖点所需行情或大盘指标不全，等待补齐")
        for lot, record in zip(lots, result["positions"], strict=True):
            if record["action"] == "sell":
                lot.update(exit_signal_date=day, exit_rules=record["exit_rules"])
    for key, group in groups.items():
        lot = group["position"]
        candidate = signals["groups"][key]["candidate"]
        group["next_buy"] = (dict(candidate, signal_date=day)
                             if candidate and (not lot or lot["exit_signal_date"]) else None)
        equity = group["cash"] + (lot["marked_value"] if lot else 0.)
        group["peak"] = max(group["peak"], equity)
        group["max_drawdown_pct"] = max(group["max_drawdown_pct"], 100 * (1 - equity / group["peak"]))
        group.update(equity=equity, nav=equity / INITIAL,
                     net_return_pct=100 * (equity / INITIAL - 1),
                     net_win_pct=100 * group["wins"] / group["closed"] if group["closed"] else None)


def _fill_reader(market, cache, through):
    scale = PriceScale(cache, ROOT / "data/adj/adj_factor.pkl")
    end = max(market)
    bounds = DailyPriceBounds(min(V7.HISTORY_START, through), through)
    master = None

    def fill(code, day, side):
        nonlocal master
        if master is None:
            master = load_master(through)
        if side == "buy" and not eligible(master, code, day):
            return None, None, "成交日不符合主板非ST资格"
        quote = bounds.quote(code, day, market[day].get(code))
        if (day, code) in bounds.missing:
            raise ValueError(f"{day} {code} 官方价格边界缺失")
        factor = scale(code, day) / scale(code, end)
        px = trade_price(quote, side=side, code=code, date=day, name=stock_name(master, code, day),
                         scale=factor)
        if px is None:
            return None, None, "停牌、缺开盘价或触及该方向的价格边界"
        if side == "buy" and high_open_blocked(px, quote.get("pre_close"), V7.ABORT_OPEN_GAP_PCT, factor):
            return None, None, "缺除权参考价或达到当日高开放弃价"
        return px, scale.raw_close(code, day, px, end), None

    return fill


def advance(day: str, market: dict, cache: Path, signals: dict, *, directory: Path) -> dict:
    """Publish one immutable close per date. Replay gaps only from observed signal archives."""
    directory = Path(directory)
    folder = directory / "accounts"
    folder.mkdir(parents=True, exist_ok=True)
    if day != signals["date"] or day not in market:
        raise ValueError(f"信号日期与交易日不一致 {day}")
    with FileLock(str(folder / ".write.lock"), timeout=60):
        dest = folder / f"{day}.json"
        if dest.exists():
            return _read(dest)
        dates = sorted(p.stem for p in folder.glob("????????.json"))
        if dates and dates[-1] > day:
            raise ValueError("不能在后续账户快照之前插入历史账目")
        prior = _read(folder / (dates[-1] + ".json")) if dates else None
        archived = directory / "signals"
        profile = signals.get("rule_profile")
        # 早期快照没有 rule_profile 字段（2026-12-07 及以前），回查当日冻结信号补出档案名。
        prior_profile = prior.get("rule_profile") if prior else None
        if prior and not prior_profile:
            prior_signal = archived / (prior["date"] + ".json")
            if prior_signal.exists():
                prior_profile = _read(prior_signal).get("rule_profile")
        restarted = False
        if prior and profile and prior_profile and prior_profile != profile:
            # ★ 2026-12-08：档案切换必须**分段**，不能把两套参数接成一条净值曲线。
            #   旧档（train_net）与现行档（p01_net）的 min_amt / min_sec_ret5 / turn_ratio_max /
            #   disable_sell_rules 四项本就不同；直接续记等于把两个策略的收益相加，两边都不可比。
            #   前提是这一段已空仓 —— 还有头寸时静默重置会凭空抹掉一笔正在观察的仓位。
            live = [k for k, g in prior["groups"].items() if g.get("position") or g.get("next_buy")]
            if live:
                raise ValueError(
                    f"{prior['date']}→{day} 档案 {prior_profile}→{profile}，"
                    f"但 {live} 仍有未了结头寸或待买委托；跨档案记账会混成一条净值曲线，需人工处理")
            _archive_epoch(folder, prior, prior_profile)
            prior = None
            restarted = True
        # ★ 2026-12-09 修复：同一档案内 config 增加参数（如六规则下沉后新增六键）时，
        #   params 会与旧账户不一致；旧实现直接报「规则参数与冻结观察组不一致」。
        #   若旧账户仍空仓，按新参数开启新 epoch（归档旧段），不把两套参数接成一条曲线。
        if prior and signals.get("params") != prior.get("params"):
            live = [k for k, g in prior["groups"].items() if g.get("position") or g.get("next_buy")]
            if live:
                raise ValueError(
                    f"{prior['date']}→{day} 同档案参数变化，但 {live} 仍有未了结头寸/待买委托；"
                    "跨参数记账会混成一条净值曲线，需人工处理")
            _archive_epoch(folder, prior, prior.get("rule_profile") or signals.get("rule_profile") or "unknown")
            prior = None
            restarted = True
        if prior:
            first = prior["date"]
        elif restarted:
            first = day
        else:
            first = min([day, *(p.stem for p in archived.glob("????????.json") if p.stem <= day)])
        if first not in market:
            raise ValueError(f"行情缺少账户起始或前次记账日 {first}")
        calendar = sorted(d for d in market if first <= d <= day)
        fee = prior["cost_roundtrip_pct"] if prior else round_trip_pct(INITIAL, "600000.SH")
        side = sqrt(1 - fee / 100)
        fill = _fill_reader(market, cache, day)
        for date in calendar[int(bool(prior)):]:
            path = archived / (date + ".json")
            if date != day and not path.exists():
                raise FileNotFoundError(f"缺少 {date} 当时冻结的收盘信号：{path}")
            plan = signals if date == day else _read(path)
            if plan["date"] != date or set(plan["groups"]) != set(GROUPS):
                raise ValueError(f"{date} 冻结信号的账户或日期不一致")
            if prior and plan.get("prior_close_date") != prior["date"]:
                raise ValueError(f"{date} 交易日历不连续，不能跳过开盘撮合")
            if plan["params"] != V7.as_backtest_args():
                raise ValueError(f"{date} 收盘信号参数与现行 config 不一致")
            if prior and plan["params"] != prior["params"]:
                raise ValueError(f"{date} 规则参数与冻结观察组不一致")
            groups = deepcopy(prior["groups"]) if prior else {k: _initial() for k in GROUPS}
            for group in groups.values():
                _opening(group, date, market, fill, side)
            _close(groups, date, plan, market, cache, side)
            prior = dict(date=date, started=prior["started"] if prior else date, groups=groups,
                         initial_cash=INITIAL, cost_roundtrip_pct=fee, params=plan["params"],
                         rule_profile=plan.get("rule_profile"),
                         execution="模拟单仓，竞价前可用资金，按开盘价及官方边界撮合，未施加成交量限额")
            _atomic_json(folder / (date + ".json"), prior)
        return prior
