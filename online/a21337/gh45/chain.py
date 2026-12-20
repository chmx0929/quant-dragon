"""从 18 日交接原件连续复核 GH45 计划、晨核和回读。旧账不重复计入新账。"""

from __future__ import annotations

from dataclasses import dataclass, field

from config import a21337_gh45 as cfg
from .. import provider as src, snapshot
from ..archive import hash_record, executable
from ..provider import check
from . import account, closing, eligibility, journal, market, morning, seed, strategy


@dataclass
class Chain:
    last: dict
    context: dict
    plans: list = field(default_factory=list)
    morning: dict | None = None
    proof: str | None = None
    mornings: int = 0
    confirmed: int = 0
    missing: list = field(default_factory=list)
    no_morning: list = field(default_factory=list)

    def status(self):
        book = self.last["account"]
        wallet_status = {}
        for w, wallet in book["wallets"].items():
            pos = next((p for p in book["positions"] if p["wallet"] == w), None)
            details = None
            if pos:
                details = dict(
                    code=pos["code"],
                    signal=pos["signal"],
                    entry_day=pos["entry_day"],
                    branch=pos["branch"],
                    days=pos["days"],
                    remaining=account.remaining(pos),
                    market_value=account.value(pos),
                    stale=pos["stale"],
                    approved_extra=pos["approved_extra"],
                    pieces=pos["pieces"],
                )
            wallet_status[w] = dict(
                cash=wallet["cash"],
                closed=wallet["closed"],
                history_size={k: len(v) for k, v in wallet["history"].items()},
                position=details,
            )
        return dict(
            wallet_status=wallet_status,
            next_orders=[
                {k: o[k] for k in ("wallet", "code", "budget", "cap_bp")}
                for o in self.last["orders"]
            ],
            pending_exit=self.last["has_sell"],
            last_warning=self.last["warning"],
            eligibility_sha256=cfg.ELIGIBILITY_SHA,
            verified_plans=len(self.plans),
            verified_mornings=self.mornings,
            first_sha256=self.plans[0]["sha256"],
            last_plan=self.last["date"],
            last_sha256=self.last["sha256"],
            next_day=self.last["next_day"],
            pending_morning=self.morning["date"] if self.morning else None,
            confirmed_dispatches=self.confirmed,
            missing_dispatches=self.missing,
            missing_mornings=self.no_morning,
        )


def verify_result(data, expected):
    fixed = {
        "kind",
        "date",
        "algo",
        "rule",
        "fingerprint",
        "mode",
        "created_at",
        "previous",
        "previous_sha256",
        "sha256",
    }
    body = {k: v for k, v in data.items() if k not in fixed}
    if hash_record(body) != hash_record(expected):
        diff = sorted(
            k
            for k in set(body) | set(expected)
            if k not in body
            or k not in expected
            or hash_record(body[k]) != hash_record(expected[k])
        )
        raise src.InputError("GH45 复算差异 " + data["date"] + " " + ",".join(diff[:5]))


def replay_plan(cache, data, last, receipt, proof, context):
    day = data["date"]
    profile = cfg.base.RULE_PROFILE if day == cfg.FIRST_RUN else cfg.RULE_PROFILE
    cal, x = snapshot.reopen(cache, day, profile=profile)
    idx = closing.quote_index(cache, day)
    expected, groups, screen = closing.calculate(
        cal, x, last, receipt, proof, context, idx
    )
    closing.evidence(cache, day, groups, screen, idx, save=False)
    verify_result(data, expected)


def movement(last, data, receipt, proof, context):
    """常规巡检也从原账重算现金、每份余量、首名窗口和分侧历史。"""
    day = data["date"]
    if day == cfg.FIRST_RUN:
        check(
            data["bootstrap_sha256"] == hash_record(context)
            and data["observation"] == context["first_row"],
            "首跑与市场预热未衔接",
        )
    else:
        check(
            data["eligibility_sha256"] == cfg.ELIGIBILITY_SHA
            and data["history_restrictions_sha256"]
            == hash_record(context["restricted"]),
            "退市整理等历史排除清单未连续承接",
        )
    check(
        data["observation"]["day"] == day
        and data["morning_sha256"] == (receipt["sha256"] if receipt else None)
        and data["dispatch_sha256"] == proof,
        "收盘、晨核或确认日期不一致",
    )
    regime = market.factors([*context["rows"], data["observation"]], data["market"])
    check(hash_record(regime) == hash_record(data["regime"]), "市场指标与历史不连续")
    leg, old, mature = strategy.gates(data["market"], regime)
    counts = data["funnel_counts"]
    signal = data["signal"]
    check(
        leg.buy == data["side"]
        and leg.name == data["branch"]
        and old == data["original_gate"]
        and mature == data["mature_gate"]
        and (old or mature) == data["market_gate"]
        and list(counts) == list(strategy.LABELS)
        and all(type(v) is int and v >= 0 for v in counts.values())
        and list(counts.values()) == sorted(counts.values(), reverse=True)
        and counts["market"] == (counts["technical"] if old or mature else 0)
        and counts["ranking"]
        == int(bool(counts["market"]))
        == int(bool(data["top_code"]))
        and counts["momentum"] == int(bool(signal))
        and counts["mature"] == int(bool(signal and mature))
        and counts["defense"] == int(bool(signal and mature and not regime["skip"]))
        and counts["final"] == int(data["has_buy"])
        and data["funnel_last"]
        == next((k for k in reversed(counts) if counts[k]), None)
        and len(data["funnel_stocks"]) == counts.get(data["funnel_last"], 0),
        "GH45 首名、市场或漏斗链不符",
    )
    if signal:
        check(
            signal["code"] == data["top_code"]
            and signal["side"] == leg.buy
            and signal["day"] == day
            and data["momentum_pass"] is not False,
            "信号与排序不一致",
        )
    book, events = closing.reconcile(
        last,
        day,
        data["next_day"],
        receipt,
        proof,
        data["settlement_ticks"],
        regime,
        signal,
    )
    blocked = (
        data["reason"]
        if (not counts["defense"] or data["conflicts"] or cfg.STATUS != "active")
        else ""
    )
    orders, allocation = strategy.propose(
        book, signal, regime, context["memory"], blocked
    )
    memory = strategy.remember(context["memory"], day, signal)
    for k, v in (
        ("account", book),
        ("events", events),
        ("orders", orders),
        ("allocation", allocation),
        ("memory", memory),
    ):
        check(
            hash_record(data[k]) == hash_record(v),
            "GH45 前后账本不一致 " + day + " " + k,
        )


def inspect(live, cache, *, full=False, through=None, latest=False):
    previous, bridge = journal.handoff(live)
    days = journal.files(live)
    check(
        days and days[0] == cfg.FIRST_RUN, "GH45 首跑原件缺失，不得退回 v4 或跨日补建"
    )
    initial, _ = seed.read(cache, verify=full)
    state = Chain(previous, initial)
    last_plan = (
        max(d for d in days if journal.path(live, "plan", d).is_file())
        if journal.path(live, "plan", days[0]).is_file()
        else ""
    )
    check(last_plan, "缺少首跑计划")
    for day in days:
        first = day == cfg.FIRST_RUN
        if first:
            receipt = bridge
            proof = None
        else:
            check(day == state.last["next_day"], "缺失上一计划或存在跨日晨核 " + day)
            receipt = None
            if journal.path(live, "morning", day).exists():
                receipt = journal.read(live, "morning", day)
                journal.link(receipt, state.last)
                morning.verify(cache, state.last, receipt)
                state.mornings += 1
            proof = journal.dispatch(live, day, receipt)
            if proof:
                state.confirmed += 1
            if executable(receipt) and not proof:
                state.missing.append(day)
        if not journal.path(live, "plan", day).is_file():
            check(
                not first and receipt is not None and day == days[-1],
                "孤立晨核或确认凭证",
            )
            state.morning = receipt
            state.proof = proof
            break
        current = journal.read(live, "plan", day)
        if not first:
            journal.link(current, state.last)
            if not receipt:
                state.no_morning.append(day)
        movement(state.last, current, receipt, proof, state.context)
        if full or (latest and day == last_plan) or day == through:
            replay_plan(cache, current, state.last, receipt, proof, state.context)
        state.context = closing.advance(state.context, current)
        if first:
            state.context = eligibility.forward(
                cache, initial, current, state.context, verify=full
            )
        state.plans.append(current)
        state.last = current
        if day == through:
            break
    if through:
        check(state.last["date"] == through, "找不到指定的 GH45 收盘计划")
    return state


def performance(plans):
    """同一信号两侧合计为一笔，用卖清日归年。初始净值固定来自 v4 空仓。"""

    def period(begin, rows):
        high = begin
        dd = 0.0
        closed = won = 0
        for r in rows:
            nav = r["account"]["nav"]
            high = max(high, nav)
            dd = max(dd, 1 - nav / high)
            for e in r["events"]:
                if "group_return" in e:
                    closed += 1
                    won += int(e["group_won"])
        return dict(
            begin=rows[0]["date"],
            end=rows[-1]["date"],
            initial_nav=begin,
            trading_days=sum(r["date"] >= cfg.EFFECTIVE for r in rows),
            closing_nav=nav,
            closed=closed,
            won=won,
            win_rate=won / closed if closed else None,
            return_rate=nav / begin - 1,
            max_drawdown=dd,
        )

    annual = {}
    initial = 1.0
    for year in sorted({p["date"][:4] for p in plans}):
        annual[year] = period(initial, [p for p in plans if p["date"][:4] == year])
        initial = annual[year]["closing_nav"]
    total = period(1.0, plans)
    last = plans[-1]["account"]
    check(
        (total["closed"], total["won"]) == (last["closed"], last["won"])
        and account.same(total["max_drawdown"], last["max_drawdown"]),
        "胜负或回撤与分组合并账冲突",
    )
    return dict(
        scope="sealed_gh45_only", effective=cfg.EFFECTIVE, total=total, annual=annual
    )
