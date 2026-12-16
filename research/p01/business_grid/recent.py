"""用有时间凭证的成员名单独立复核近期固定规则。仅计信号数，不产生委托或估算实盘收益。"""

import json
from hashlib import sha256
from unittest.mock import patch

import numpy as np
import pandas as pd

from config import roles_online, v7
from engine.v7_peer import Book
from online.p01 import roles_archive, roles_data, roles_market, roles_pick, roles_risk
from research.p01 import verify_online as ref
from . import disclosures, financial_labels, receipts, themes
from .settings import ROOT, END, check, csv, save, require

LAST = "20261214"


def reference(day):
    daily = json.loads((ROOT / f"data/live/daily_{day}.json").read_bytes())
    pick = json.loads((ROOT / daily["pick_file"]).read_bytes())
    funnel = json.loads((ROOT / daily["funnel_file"]).read_bytes())
    role = pick["context"]["role_book"]
    require(
        day == daily["as_of"] == pick["date"] == funnel["date"] == role["date"]
        and daily["params"]["sha256"] == roles_online.params_snapshot()["sha256"]
        and daily["snapshot_sha256"] == roles_archive.digest(pick)
        and roles_archive.digest(funnel) == pick["funnel_sha256"]
        and sha256((ROOT / role["file"]).read_bytes()).hexdigest() == role["sha256"]
        and funnel["check"]["ok"]
        and pick["n_candidates"] == len(funnel["survivors"]),
        "最近归档不符",
    )
    return pick


def load_panel():
    require(ref.digest(ref.PRICE) == ref.HASH, "冻结行情变化")
    p = roles_data.build_panel(LAST, all_sectors=True)
    with np.load(ref.PRICE, allow_pickle=False) as data:
        n = len(data["days"])
        require(
            p.days[:n] == data["days"].tolist()
            and p.codes == data["codes"].tolist()
            and len(p.days) == n + 1,
            "追加交易日不符",
        )
        for key in ("close", "open", "amount", "factor", "valid", "seasoned"):
            require(
                np.array_equal(getattr(p, key)[:n], data[key], equal_nan=True),
                "近期行情源有变化 " + key,
            )
        p.bounded[:n] = data["bounded"]
    return p


def industry_snapshot(p, source, keep, close, vol, members):
    amount = np.full_like(close, np.nan)
    liquid = np.zeros_like(close, bool)
    for k, (_, name) in enumerate(keep):
        names = members[k]
        cols = [p.all_col[c] for c in sorted(names) if c in p.all_col]
        a = p.all_amount[: len(close), cols]
        liquid[:, k] = np.isfinite(a).sum(axis=1) >= 5
        amount[:, k] = np.where(liquid[:, k], np.nansum(a, axis=1), np.nan)
    trend = themes.trends(close, amount, vol)
    inventory = pd.read_csv(
        disclosures.CACHE / "inventory.csv", dtype={"period": str}
    ).set_index(["period", "source"])
    reports = receipts.period_data(receipts.window(LAST), inventory)
    candidates = reports.groupby("code").bz_item.unique().to_dict()
    hits = []
    for k, (_, name) in enumerate(keep):
        keys = financial_labels.keys(source, name)
        for code in sorted(members[k]):
            for item in candidates.get(code, ()):
                kw = financial_labels.proof(name, item, keys)
                if kw:
                    hits.append((code, item, k, kw))
    items = reports.merge(
        pd.DataFrame(hits, columns=["code", "bz_item", "k", "hit"]),
        on=["code", "bz_item"],
    )
    evidence = items.sort_values(
        ["k", "code", "bz_sales", "bz_code", "bz_item"],
        ascending=[True, True, False, False, True],
        kind="stable",
    ).drop_duplicates(["k", "code"])
    return liquid, trend, evidence


def day_candidates(p, m, book, day, context, excluded):
    t = p.pos[day]
    ok = (
        p.available[t]
        & roles_pick.rise_pass(p.pct[t])
        & (p.amount[t] * 1000 >= v7.MIN_AMT)
    )
    seen = []
    for j in np.flatnonzero(ok):
        c = p.codes[j]
        value = context["mv"].get(c)
        if c in excluded or not value or not 0 < value <= v7.MAX_MV_YI:
            continue
        z = p.adj[t - 60 : t, j]
        a, r = p.amount[t - 20 : t, j], p.pct[t - 20 : t, j]
        if not (
            np.isfinite(z).all()
            and roles_pick.above(z[-5:].mean(), z[-20:].mean())
            and roles_pick.above(z[-20:].mean(), z.mean())
            and roles_pick.setup(z, p.adj[t, j], a, r, p.amount[t, j])
        ):
            continue
        tail = m.tail_pct(day, c)
        require(tail is not None, "缺近期尾盘数据 " + day + " " + c)
        if tail > v7.TAIL30_MAX:
            continue
        lock = book.link(day, c)
        same = set()
        if lock:
            start = p.pos[lock["confirmed"]]
            require(1 <= t - start <= 120, "近期行情越界")
            for other in lock["members"]:
                col = p.col[other]
                if (
                    other != c
                    and p.available[t, col]
                    and p.bounded[t, col]
                    and np.isfinite(p.ret[t, col])
                    and p.suitable[start : t + 1, col].all()
                ):
                    same.add(other)
        seen.append((c, j, same, book.measure(day, c, lock)["weak"]))
    return seen


def validate(p, book, market, day, keep, members, inputs):
    liquid, trend, evidence = inputs
    require(receipts.window(day) == receipts.window(LAST), "近期财报换期")
    t = p.pos[day]
    f = market.features(day)
    reference_row, _, _ = roles_pick.choose(market, book, day, details=False)
    result = dict(
        day=day,
        after_test=day > END,
        score=f["score"],
        limits=f["count"],
        bull=f["bull"],
        gate=bool(reference_row["market_pass"]),
        online=reference_row["n_candidates"],
        stock=0,
        theme=0,
        linked=0,
        disclosed=0,
        qualified=0,
        price=0,
        passed=0,
    )
    if not result["gate"]:
        return result
    risk = roles_risk.flags(day, p.codes)
    require(risk["available"], "近期风险数据不全")
    seen = day_candidates(p, market, book, day, f, risk["cuts"])
    result["stock"] = len(seen)
    pairs = []
    for c, j, peers, weak in seen:
        for k, codes in enumerate(members):
            if c not in codes:
                continue
            pairs.append(
                dict(
                    code=c,
                    k=k,
                    period=receipts.window(day),
                    day=day,
                    j=j,
                    link=bool(peers & codes),
                    weak=weak,
                )
            )
    if not pairs:
        return result
    pairs = pd.DataFrame(pairs)
    result["theme"] = pairs.code.nunique()
    lit = pairs[pairs.link]
    result["linked"] = lit.code.nunique()
    if lit.empty:
        return result
    rows = receipts.ranked(evidence, lit)
    result["disclosed"] = rows.code.nunique()
    qualified = rows[rows.is_main | rows.is_front]
    result["qualified"] = qualified.code.nunique()
    accepted = set()
    left = set()
    for item in qualified.itertuples():
        k = item.k
        if not (
            liquid[t, k]
            and trend["regular"][t, k]
            and trend["flow"][t, k]
            and (not f["bull"] or trend["bull"][t, k])
        ):
            continue
        low = trend["low"][t, k]
        if not p.adj[t, item.j] >= p.adj[low, item.j] > 0:
            continue
        left.add(item.code)
        if not item.weak:
            accepted.add(item.code)
    result["price"] = len(left)
    result["passed"] = len(accepted)
    return result


def main():
    check()
    allowed, why = v7.research_allowed(LAST, "tuning")
    require(allowed, why)
    actual = reference(LAST)
    p = load_panel()
    print("recent panel", len(p.days), flush=True)
    book = Book(p)
    require(
        len(book.waves) == actual["context"]["role_book"]["total"], "近期角色数量变化"
    )
    market = roles_market.Market(p, replay=True)
    source, keep, _, _ = themes.source()
    with patch.object(themes, "END", LAST):
        observed = themes.observed_edges(p, keep)
        c, vol = themes.load_market(p, keep)
    require(len(observed) == len(keep), "缺概念成分凭证")
    start = max(min(d for d, _ in seq) for seq in observed.values())
    history = {}
    rows = []
    for day in p.days[p.pos[start] :]:
        dates, sets = zip(
            *(
                max(((d, n) for d, n in observed[k] if d <= day), key=lambda z: z[0])
                for k in range(len(keep))
            ),
            strict=True,
        )
        if dates not in history:
            history[dates] = industry_snapshot(p, source, keep, c, vol, sets)
            print("members", sorted(set(dates)), sum(map(len, sets)), flush=True)
        row = validate(p, book, market, day, keep, sets, history[dates])
        row["members"] = max(dates)
        rows.append(row)
    require(
        rows[-1]["online"] == actual["n_candidates"]
        and rows[-1]["score"] == actual["sent_score"]
        and rows[-1]["limits"] == actual["limit_up_count"],
        "收盘归档数字不符",
    )
    d = pd.DataFrame(rows)
    csv("recent_signals.csv", d)
    save(
        "recent_check.json",
        dict(
            start=start,
            end=LAST,
            signal_days=len(d),
            after_test=int(d.after_test.sum()),
            dates=sorted({t for dates in history for t in dates}),
            observed=len(observed),
            archive_profile=actual["rule_profile"],
            role_count=len(book.waves),
            archive_day=actual["date"],
        ),
    )
    print(d.to_string(index=False), flush=True)


if __name__ == "__main__":
    main()
