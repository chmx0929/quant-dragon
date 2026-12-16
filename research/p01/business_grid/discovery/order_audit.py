"""用独立行情副本、上市档案与事后披露逐条核验。额外披露仅用于审计，不得回流信号。"""

from decimal import Decimal, ROUND_CEILING
from pathlib import Path
import argparse
import json
import re
from unittest.mock import patch
import numpy as np
import pandas as pd

from . import guarded, gross, panel, pool, recipes, spot, strict, event_checks as ec
from .common import init, table, dump, digest
from ..settings import require, END
from .. import risk_view

BASE = guarded.DIR
OUT = BASE / "checks"
FOCUS = ("online", "s0", "s510", "s2028", "r0", "m0", "recent_priority")


def inputs(extra):
    items = [
        (BASE / "structural", "固定"),
        (strict.ROOT / "roster/evidence/verified/2", "年度"),
        (BASE / "month_review", "月度"),
    ]
    for path in extra:
        p = Path(path)
        items.append((p, "/".join(p.parts[-2:])))
    frame = []
    hashes = {}
    for root, tag in items:
        file = root / "orders.parquet"
        x = pd.read_parquet(file)
        if "slot" not in x:
            x = x.assign(slot=0)
        x["slot"] = x.slot.fillna(0).astype(int)
        x["study"] = tag
        x["kind"] = tag + "/" + x.algo
        hashes[tag] = digest(file)
        frame.append(x)
    return pd.concat(frame, ignore_index=True), hashes


def quotations():
    with patch.object(gross, "DIR", strict.ROOT.parent):
        return {
            **spot.load("daily"),
            **spot.load("stk_limit"),
            **spot.load("adj_factor"),
        }


def eligibility(p, t, j):
    code = p.codes[j]
    date = p.days[t]
    board, listed, end = p.master["stocks"][code]
    name = next(
        (
            name
            for start, stop, name in p.master["names"][code]
            if start <= date and (not stop or date <= stop)
        ),
        "",
    )
    valid = bool(
        board == "主板"
        and re.fullmatch(r"(?:00[0-9]{4}\.SZ|60[0-9]{4}\.SH)", code)
        and listed
        and listed <= date
        and (not end or date < end)
        and name
        and "ST" not in name.upper()
        and "退" not in name
        and t >= 60
        and p.days[t - 60] >= listed
    )
    return name, listed, valid


def gap(pre, cap):
    return float(
        (Decimal(str(pre)) * (10000 + int(cap)) / 10000).quantize(
            Decimal(".01"), rounding=ROUND_CEILING
        )
    )


def check_ticket(a, q, w):
    p = a.p
    t = int(w.t)
    j = int(w.j)
    e = t + 1
    name, listed, valid = eligibility(p, t, j)
    require(
        valid
        and p.available[t, j]
        and not a.risk.all[t, j]
        and w.signal == p.days[t]
        and w.code == p.codes[j],
        "信号日股票池有误 " + w.signal + " " + w.code,
    )
    detail = dict(
        name=name,
        listed=listed,
        signal=w.signal,
        code=w.code,
        cap=int(w.cap),
        entry=w.entry,
        exit=w.exit,
        exit_signal=w.exit_signal,
        rate_bp=recipes.GAPS[int(w.cap)],
    )
    if e >= a.stop:
        require(not w.entry, "最后一天不能拿到下一日报价")
        return dict(**detail, decision="样本末未执行")
    new, _, allowed = eligibility(p, e, j)

    def raw(field, k):
        return q[field][k, j]

    op = raw("open", e)
    upper, lower = raw("up_limit", e), raw("down_limit", e)
    ref = raw("pre_close", e)
    threshold = gap(ref, detail["rate_bp"]) if ref > 0 else np.nan
    status = "成交"
    if not allowed or a.risk.st[e, j]:
        status = "证券资格"
    elif a.risk.morning[e, j]:
        status = "隔夜风险"
    elif p.halted[e, j] or not (
        0 < lower <= op <= upper < 99999 and lower < upper and ref > 0
    ):
        status = "停牌或无有效报价"
    elif op >= upper:
        status = "开盘涨停"
    elif op >= threshold:
        status = "开盘价触线"
    detail.update(
        decision=status,
        scheduled=p.days[e],
        open_name=new,
        reference=ref,
        opening=op,
        up=upper,
        down=lower,
        abort=threshold,
    )
    require(bool(w.entry) == (status == "成交"), "买单核价差异 " + str(detail))
    if not w.entry:
        return detail
    require(w.entry == p.days[e] and op == w.buy and p.valid[e, j], "买入价或资格不符")
    detail.update(open_factor=raw("adj_factor", e), notional=op * raw("adj_factor", e))
    if not w.exit_signal:
        require(not w.exit, "无卖出信号提前卖出")
        return detail
    d = p.pos[w.exit_signal]
    require(d >= e, "在开仓前产生卖点")
    due = ""
    for k in range(d + 1, a.stop):
        px = raw("open", k)
        if (
            not p.halted[k, j]
            and 0 < raw("down_limit", k) < px <= raw("up_limit", k) < 99999
        ):
            due = p.days[k]
            break
    require(due == w.exit, "卖单没有在首个可交易开盘执行 " + str(detail))
    if not due:
        return detail
    s = p.pos[due]
    require(
        s > e and w.sell == raw("open", s) and w.target == w.code, "卖出价或 T+1 异常"
    )
    net = raw("adj_factor", s) * raw("open", s) / detail["notional"] - 1
    detail.update(
        sell_open=raw("open", s),
        sell_factor=raw("adj_factor", s),
        adjusted_return=net,
        error=abs(net - w.net),
        delayed=s - d - 1,
    )
    require(abs(net - w.net) < 1e-10, "复权收益误差 " + str(detail))
    return detail


def later(trades, forward):
    from . import forward_source as fs

    keys = ["ts_code", "ann_date", "float_date"]
    local = [pool.SOURCE / "float.parquet"]
    record = json.loads((forward / "source/complete.json").read_bytes())
    require(record, "缺少接续来源")
    files = sorted((forward / "source/share_float").glob("*.parquet"))
    expected = [
        (k, opts)
        for name, k, opts in fs.requests(record["days"], record["last"])
        if name == "share_float"
    ]
    require(
        record["sha"] == digest(forward / "source/queries.csv")
        and [x.stem for x in files] == [k for k, _ in expected]
        and expected[-1][1]["end_date"] >= pool.plus(END, 30),
        "接续解禁日期不完整",
    )
    extra = [fs.load(forward / "source", "share_float", k)[keys] for k, _ in expected]
    q = pd.concat(
        [pd.read_parquet(f, columns=keys) for f in local]
        + extra
        + [pd.DataFrame(risk_view.snapshot()[0])[keys]],
        ignore_index=True,
    ).drop_duplicates()
    z = (
        trades.loc[trades.entry.ne(""), ["signal", "code", "entry"]]
        .drop_duplicates()
        .copy()
    )
    z["horizon"] = (pd.to_datetime(z.entry) + pd.Timedelta(days=30)).dt.strftime(
        "%Y%m%d"
    )
    joined = z.merge(q.rename(columns={"ts_code": "code"}), on="code")
    exclude = joined[
        (joined.float_date >= joined.signal) & (joined.float_date <= joined.horizon)
    ].copy()
    exclude["late"] = exclude.ann_date >= exclude.entry
    investigations = pd.read_csv(
        ec.DIR / "cases_verified/open_seen.csv", dtype=str, keep_default_na=False
    )
    pairs = z.merge(investigations, on="code")
    active = pairs[
        (pairs.start <= pairs.entry) & (pairs.end.eq("") | (pairs.entry < pairs.end))
    ]
    require(active.empty, "未结案区间有交集")
    require(
        exclude.late.all(),
        "披露后仍买入有解禁股票 " + str(exclude.loc[~exclude.late].head()),
    )
    return exclude, dict(
        snapshots=len(files),
        latest_actual=str(q.float_date.max()),
        issuer_cases=len(investigations),
        case_conflicts=len(active),
        release_conflicts=len(exclude),
    )


def run(extra, forward, destination):
    tx, inputs_hash = inputs(extra)
    with guarded.active():
        a = panel.assets()
    q = quotations()
    require(
        len(q["open"]) == a.stop and a.p.days[a.stop - 1] == END, "补拉行情日历变化"
    )
    keys = ["signal", "code", "cap", "entry", "exit_signal", "exit"]
    unique = tx.drop_duplicates(keys)
    checks = pd.DataFrame([check_ticket(a, q, w) for w in unique.itertuples()])
    for k in keys:
        checks[k] = checks[k].fillna("")
    pairs = tx[["study", "kind", "algo", "begin", "slot", *keys, "net"]].merge(
        checks, on=keys, how="left", validate="many_to_one"
    )
    require(len(pairs) == len(tx) and pairs.decision.notna().all(), "归并核价缺行")
    priced = pairs[pairs.exit.ne("")]
    require(
        np.allclose(priced.net, priced.adjusted_return, atol=1e-10, rtol=1e-10),
        "重复交易收益不一致",
    )
    release, meta = later(checks, forward)
    late = release.drop_duplicates(["signal", "code"])[["signal", "code"]].assign(
        release=1
    )
    pairs = pairs.merge(late, on=["signal", "code"], how="left", validate="many_to_one")
    pairs["release"] = pairs.release.fillna(0).astype(int)
    pairs["entered"] = pairs.entry.ne("")
    pairs["closed"] = pairs.exit.ne("")
    report = pairs.groupby(["kind", "begin"], as_index=False).agg(
        plans=("signal", "size"),
        bought=("entered", "sum"),
        sold=("closed", "sum"),
        delayed=("delayed", "sum"),
        late=("release", "sum"),
        max_error=("error", "max"),
    )
    disputed = pairs[pairs.release.gt(0)].merge(release, on=["signal", "code", "entry"])
    for name, frame in (
        ("per_order.parquet", pairs),
        ("reviewed.csv", checks),
        ("comparison.csv", report),
        ("later.csv", disputed),
    ):
        table(destination / name, frame)
    record = dict(
        **meta,
        inputs=inputs_hash,
        plans=len(tx),
        distinct=len(checks),
        decisions=checks.decision.value_counts().to_dict(),
        conflict_focus=int(pairs.loc[pairs.algo.isin(FOCUS), "release"].sum()),
        maximum_error=float(checks.error.max()),
        files={
            s: digest(destination / s)
            for s in (
                "per_order.parquet",
                "reviewed.csv",
                "comparison.csv",
                "later.csv",
            )
        },
    )
    dump(destination / "audit.json", record)
    print(
        "plans",
        len(tx),
        "unique",
        len(checks),
        "late",
        len(release),
        record["conflict_focus"],
        record["maximum_error"],
        flush=True,
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--forward", default="20261215")
    cli.add_argument("--extra", nargs="*", default=[])
    cli.add_argument("--output", default="checks")
    opt = cli.parse_args()
    init()
    run(opt.extra, strict.ROOT / "forward" / opt.forward, BASE / opt.output)


if __name__ == "__main__":
    main()
