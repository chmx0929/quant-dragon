"""离线验收线上 12/4/19。只向 artifacts 写报告，不读实盘账户，不调用选参入口。"""

from __future__ import annotations

import hashlib
import json
from math import sqrt
from pathlib import Path

import numpy as np
import pandas as pd

from config import roles_online as rule
from config.fees import round_trip_pct
from engine.v7_peer import Book
from online.p01.roles_data import ROOT, START, build_panel, regular
from online.p01.roles_market import Market
from online.p01.roles_pick import choose
from online.p01.roles_exit import judge_one, opening_allowed, plan

REF = ROOT / "artifacts/role_lab_20261213/verified"
PRICE = ROOT / "artifacts/subjective/roles_20261213/prices.npz"
REPORT = ROOT / "artifacts/role_live_20261213/acceptance"
END, THROUGH = "20261204", "20261211"
EVIDENCE = "interaction/conditioned/evidence"
HASH = "841fcd18de52259e3734aab0670525980ba7e4c0558ef22c5b26a3b1e1c26490"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def panel():
    """独立重读线上原价母版。历史开盘的停牌和上下界使用封存的逐股官方数据。"""
    require(digest(PRICE) == HASH, "价格参考文件变化")
    with np.load(PRICE, allow_pickle=False) as src:
        hi, lo = src["ceiling"], src["floor"]
        limits = dict(zip(src["codes"], zip(hi[-1], lo[-1], strict=True), strict=True))
        p = build_panel(THROUGH, limits=limits, all_sectors=True)
        for k in (
            "days",
            "codes",
            "open",
            "close",
            "pre_close",
            "amount",
            "factor",
            "valid",
            "seasoned",
            "delisted",
        ):
            require(
                np.array_equal(
                    getattr(p, k), src[k], equal_nan=k not in ("days", "codes")
                ),
                k,
            )
        p.ceiling, p.floor, p.halted = hi, lo, src["halted"]
        p.bounded = regular(hi, lo)
        require(np.array_equal(p.bounded, src["bounded"]), "官方边界不符")
    return p


def match(p, t, code, side):
    j = p.col[code]
    allowed = opening_allowed(
        side,
        p.open[t, j],
        p.pre_close[t, j],
        p.ceiling[t, j],
        p.floor[t, j],
        eligible=p.valid[t, j],
        halted=p.halted[t, j],
    )
    return float(p.open[t, j] * p.factor[t, j]) if allowed else None


def simulate(m, book):
    """逐日先执行昨晚计划再按收盘判定，最后才读参考订单。"""
    p = m.p
    side = sqrt(1 - round(round_trip_pct(1_000_000), 8) / 100)
    bids, timeline, observations, candidates, recent = [], [], [], [], []
    held = pending = bid = None
    cash, units = 1.0, 0.0
    for t in range(p.pos[START], len(p.days)):
        day = p.days[t]
        rec, _, base = choose(m, book, day, details=False)
        require(not rec["tail30_missing"], f"{day} 缺尾盘报价")
        if day > END:
            recent.append(
                dict(
                    day=day,
                    candidates=rec["n_candidates"],
                    confirmed=sum(w.confirmed == t for w in book.waves),
                )
            )
            continue
        sold = bought = missed = delayed = 0
        if pending:
            price = match(p, t, held["code"], "sell")
            if price is None:
                delayed = 1
            else:
                cash = units * price * side
                bids[-1].update(exit=day, net=cash / bids[-1]["spent"] - 1)
                held = pending = None
                sold = 1
        if bid:
            require(not sold and not held, "不允许同开盘换仓")
            price = match(p, t, bid["code"], "buy")
            if price:
                held = dict(
                    code=bid["code"], entry_date=day, peer_lock=bid["peer_lock"]
                )
                units = cash * side / price
                cash = 0.0
                bought = 1
                bids[-1].update(entry=day)
            else:
                missed = 1
            bid = None
        positions = []
        nav = cash
        if held:
            nav = units * p.mark[t, p.col[held["code"]]]
            if pending:
                positions.append(pending)
            else:
                x = judge_one(
                    book, m.scores, day, held, bids[-1]["signal"], held["peer_lock"]
                )
                positions.append(x)
                observations.append(
                    dict(
                        day=day,
                        code=x["code"],
                        wave=x["wave"],
                        age=x["trade_session"],
                        protected=x["protected"],
                        rule=x["rule"],
                        peak=x["peak_adjusted"],
                        flex=x["peer"]["flex"]["weak"],
                        followers=x["peer"]["followers"]["weak"],
                    )
                )
                if x["action"] == "sell":
                    pending = x
                    bids[-1].update(
                        exit_signal=day,
                        reason=dict(trail_give=2, max_hold=3, follow=4)[x["rule"]],
                    )
        decision = plan(
            rec,
            dict(positions=positions, status="ok" if held else "empty"),
            dict(status="consistent", derived=[held] if held else []),
            dict(level="ok", block_new=False),
        )
        if decision["buy_code"] and day < END:
            bid = rec["candidates"][0]
            bids.append(dict(signal=day, code=bid["code"], spent=cash))
        for k, row in enumerate(base, 1):
            lk, peer = row["peer_lock"], row["peer"]
            first = bool(
                rec["candidates"] and row["code"] == rec["candidates"][0]["code"]
            )
            action = (
                "避弱剔除"
                if peer["weak"]
                else ("排序靠后" if not first else "收盘有仓" if held else "拟买")
            )
            candidates.append(
                dict(
                    signal=day,
                    code=row["code"],
                    rank=k,
                    first_12=first,
                    action_12=action,
                    wave=lk["wave"] if lk else -1,
                    role=peer["mask"] if lk else -1,
                    weak=peer["weak"],
                    strong=peer["strong"],
                    n=peer["group"]["n"],
                    up=peer["group"]["up"],
                    flex_n=peer["flex"]["n"],
                    followers_n=peer["followers"]["n"],
                )
            )
        timeline.append(
            dict(
                day=day,
                nav=nav,
                cash=cash,
                positions=int(bool(held)),
                bids=int(bool(bid)),
                pending=int(bool(pending)),
                buys=bought,
                sells=sold,
                missed=missed,
                delayed=delayed,
            )
        )
    return dict(
        orders=bids,
        nav=timeline,
        observations=observations,
        decisions=candidates,
        recent=recent,
    )


def references():
    key = json.loads((Path(__file__).parent / "roles/reference.json").read_bytes())
    require(digest(REF / "outputs.json") == key["sha256"], "参考清单变化")
    hashes = json.loads((REF / "outputs.json").read_bytes())["files"]

    def path(name):
        require(digest(REF / name) == hashes[name], f"参考文件改变 {name}")
        return REF / name

    return path


def check_book(book, path):
    old = pd.read_parquet(path("waves_peer_20261204.parquet"))
    ref = pd.read_parquet(path("roles_peer_20261204.parquet"))
    waves = [w for w in book.waves if w.confirmed <= book.p.pos[END]]
    require(len(waves) == len(old), "行情数不符")
    for prior, w in zip(old.itertuples(), waves, strict=True):
        require(
            (prior.wave, prior.start_idx, prior.confirm_idx)
            == (w.wave, w.start, w.confirmed)
            and np.array_equal(prior.members, w.members),
            f"成员或日期不符 {w.wave}",
        )
    masks = {
        (w.wave, j): mask
        for w in waves
        for j, mask in zip(w.members, w.masks, strict=True)
        if mask
    }
    require(
        len(masks) == len(ref)
        and all(masks[r.wave, r.j] == r.mask for r in ref.itertuples()),
        "角色位不同",
    )
    return len(waves), len(masks)


def post_weak_reference(raw, book):
    """逐项复核旧证据的避弱判定，再与当前 choose 的候选顺序对齐。

    旧证据先排序再避弱。当前 choose 在生成 base 前已经剔除弱组。
    只有角色、波段和非首选状态均符合预期时，才允许从参考表排除。
    """
    peer = raw[raw.source == "peer"].sort_values(["signal", "rank"])
    require(not peer.duplicated(["signal", "code"]).any(), "重复参考候选")
    for r in peer[peer.weak].itertuples():
        lock = book.link(r.signal, r.code)
        observed = book.measure(r.signal, r.code, lock)
        require(
            observed["weak"]
            and not r.first_12
            and lock["wave"] == r.wave
            and observed["flex"]["weak"] == r.flex_weak
            and observed["followers"]["weak"] == r.followers_weak,
            f"避弱证据不符 {r.signal} {r.code}",
        )
    # 只为对照重编同一信号日的剩余名次，保留原始证据和生产选股顺序。
    eligible = peer[~peer.weak].copy()
    eligible["rank"] = eligible.groupby("signal").cumcount() + 1
    return eligible, int(peer.weak.sum())


def compare(p, book, out):
    path = references()
    waves, masks = check_book(book, path)
    raw = pd.read_csv(path(EVIDENCE + "/decisions.csv"), dtype={"signal": str})
    eligible, excluded = post_weak_reference(raw, book)
    expected = {(r.signal, r.code): r._asdict() for r in eligible.itertuples()}
    actual = {(r["signal"], r["code"]): r for r in out["decisions"]}
    require(len(actual) == len(out["decisions"]), "重复候选")
    require(not any(r["weak"] for r in actual.values()), "避弱候选泄漏")
    require(
        expected.keys() <= actual.keys(), f"候选丢失 {expected.keys() - actual.keys()}"
    )
    for pair, x in expected.items():
        for k, value in actual[pair].items():
            require(value == x[k], f"候选不符 {pair} {k} {value} {x[k]}")
    # 旧缓存用末日复权锚点，3.91 元恰等于此前 7 日均值，旧实现大了 4.44e-16。
    # 这里仅验收差异。生产代码不读任何名单，也不对该交易日或证券作特殊处理。
    extras = sorted(actual.keys() - expected.keys())
    require(extras == [("20241206", "002390.SZ")], f"未解释的增量 {extras}")
    for day, code in extras:
        t, j = p.pos[day], p.col[code]
        z = p.adj[t - 8 : t, j]
        require(
            abs(z[-1] - z[:-1].mean()) < 1e-12 and not actual[day, code]["first_12"],
            "额外候选非均线等价或改变了首选",
        )
    obs = pd.read_parquet(path(EVIDENCE + "/days.parquet"))
    names = {
        None: "持有",
        "trail_give": "最高收盘回撤5%",
        "max_hold": "第4日及以后到期",
        "follow": "同伴走弱",
    }
    for row, ref in zip(
        out["observations"], obs[obs.case == rule.REFERENCE].itertuples(), strict=True
    ):
        require(
            (
                row["day"],
                row["code"],
                row["age"],
                row["protected"],
                row["flex"],
                row["followers"],
                names[row["rule"]],
            )
            == (
                ref.day,
                ref.code,
                ref.day_order,
                ref.protect,
                ref.flex_weak,
                ref.followers_weak,
                ref.reason,
            )
            and (row["wave"] if row["wave"] is not None else -1) == ref.wave
            and abs(row["peak"] - ref.peak) < 1e-8,
            f"持仓日不符 {row} {ref.reason} {ref.wave}",
        )
    folder = EVIDENCE + "/" + rule.REFERENCE
    orders = pd.read_csv(path(folder + "/orders.csv"))
    for row, ref in zip(out["orders"], orders.itertuples(), strict=True):
        require(row["code"] == ref.code, f"证券不同 {row}")
        for k in ("signal", "entry", "exit_signal", "exit", "reason"):
            value = getattr(ref, k)
            require(
                (int(row[k]) if k in row else None)
                == (None if pd.isna(value) else int(value)),
                f"成交路径不同 {k} {row}",
            )
        if "net" in row:
            require(abs(row["net"] - ref.net) < 1e-10, f"逐笔收益不符 {row}")
    nav = pd.read_csv(path(folder + "/nav.csv"))
    daily = pd.DataFrame(out["nav"]).astype({"day": int})
    for col in nav.columns:
        require(
            np.allclose(daily[col], nav[col], atol=1e-10, rtol=0), f"日账户 {col} 不同"
        )
    closed = [v for v in out["orders"] if "exit" in v]
    wins = sum(r["net"] > 1e-12 for r in closed)
    return dict(
        reference=rule.REFERENCE,
        profile=rule.params_snapshot(),
        start=START,
        end=END,
        days=len(nav),
        waves=waves,
        roles=masks,
        verified_candidates=len(expected),
        verified_weak_exclusions=excluded,
        ma_equal_non_winners=extras,
        top1_days=sum(v["first_12"] for v in actual.values()),
        planned=len(orders),
        closed=len(closed),
        wins=wins,
        observations=len(out["observations"]),
        net_pct=float((daily.nav.iloc[-1] - 1) * 100),
        win_pct=100 * wins / len(closed),
        dd_pct=float((1 - daily.nav / daily.nav.cummax()).max() * 100),
        max_nav_error=float((daily.nav - nav.nav).abs().max()),
        extension=out["recent"],
    )


def main():
    p = panel()
    book = Book(p)
    out = simulate(Market(p, replay=True), book)
    result = compare(p, book, out)
    REPORT.mkdir(parents=True, exist_ok=True)
    for k, rows in out.items():
        pd.DataFrame(rows).to_csv(
            REPORT / (k + ".csv"), index=False, encoding="utf-8-sig"
        )
    result["files"] = {k: digest(REPORT / (k + ".csv")) for k in out}
    (REPORT / "verified.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False),
        encoding="utf8",
    )
    print({k: v for k, v in result.items() if k not in ("files", "profile")})


if __name__ == "__main__":
    main()
