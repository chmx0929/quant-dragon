"""独立逐笔复算。按日读取持仓状态，跟踪开盘成交、取消、待卖与收盘盯市。"""

from decimal import Decimal, ROUND_CEILING
import json
import numpy as np
import pandas as pd

from .common import OUT, TAPES, load, folder
from .rules import EXITS, CAPS, NAMES
from .select import routing, metric

REFERENCE = TAPES / "decisions/witness/history/anchors/accounts/source/base/base"


def stats(daily):
    a = daily.nav.to_numpy(float)
    peak = np.maximum.accumulate(np.r_[1.0, a])[1:]
    dd = float(np.max(1 - a / peak))
    n, w = int(daily.n.sum()), int(daily.w.sum())
    return dict(
        n=n,
        w=w,
        win=w / n if n else np.nan,
        net=float(a[-1] - 1.0),
        dd=dd,
        combined=metric(a[-1], dd, n, w) if n else np.nan,
    )


def periods(daily):
    nav = daily.nav.to_numpy()
    r = nav / np.r_[1.0, nav[:-1]]
    yr = daily.day.astype(str).str[:4].to_numpy(int)
    rows = []
    for k, ix in [("full", yr > 0), ("train", yr <= 2024), ("test", yr >= 2025)] + [
        (str(y), yr == y) for y in np.unique(yr)
    ]:
        if not ix.any():
            continue
        seg = daily[ix].copy()
        seg["nav"] = np.cumprod(r[ix])
        rows.append(dict(period=k, **stats(seg)))
    return rows


def hit_limit(op, ref, cap):
    threshold = (Decimal(str(ref)) * (10000 + int(cap)) / 10000).quantize(
        Decimal(".01"), rounding=ROUND_CEILING
    )
    return Decimal(str(op)) >= threshold


def signal_reason(x, peers, t, j, valid, index, mark, cost, high, duration, rule):
    h, take, stop, trig, trail = rule
    if duration >= h:
        return "持有到期"
    if take and mark >= cost * (1 + take / 100.0 - 1.0e-11):
        return "收盘止盈"
    if stop and mark <= cost * (1 - stop / 100.0 + 1.0e-11):
        return "收盘止损"
    if trail and mark <= high * (1 - trail / 100.0 + 1.0e-11):
        return "移动止盈"
    if trig == 2 and x[t, j, NAMES.index("ma5")] < 0:
        return "破前5日线"
    if trig == 4 and (index[t] < -1.5 or x[t, j, 0] < -5.0):
        return "市场或个股急弱"
    if trig in (1, 3):
        ids = peers[valid[t, peers]]
        if len(ids) >= 2 and (x[t, ids, 0] > 0).mean() < 0.5:
            a = x[t, ids, 0 if trig == 1 else 1].astype(float)
            a = a[np.isfinite(a)]
            if len(a) >= 2 and a.mean() < (-0.5 if trig == 1 else -1.0):
                return "同伴走弱" if trig == 1 else "同伴退潮"
    return ""


class Replay:
    def __init__(self, tag):
        self.tag = tag
        for key in (
            "picks",
            "gates",
            "gap",
            "opening",
            "mark",
            "valid",
            "eligible",
            "members",
            "features",
            "sale",
            "raw_open",
            "raw_ref",
            "graph_days",
            "graph_codes",
            "events",
            "sold",
        ):
            setattr(self, key, load(tag, key))
        self.index = pd.read_csv(folder(tag) / "market.csv").e1.to_numpy()
        self.codes = self.graph_codes.tolist()
        self.days = self.graph_days.tolist()

    def accepts(self, t, j, cap):
        if not np.isfinite(self.gap[t, j]):
            return False
        hit = hit_limit(self.raw_open[t, j], self.raw_ref[t, j], cap)
        assert hit == (self.gap[t, j] >= cap)
        return not hit

    def run(self, model, start="", until="", route=None, check=True):
        route = routing(self.tag, model) if route is None else route
        first = int(self.graph_days.searchsorted(start))
        last = (
            int(self.graph_days.searchsorted(until, side="right"))
            if until
            else len(route)
        )
        days = self.days
        cash = 1.0
        logs = []
        active = None
        plan = None
        j = entry = expected = -1
        cost = np.nan
        nav = []
        for t in range(first, last):
            n = w = 0
            if active and active.get("why") and self.sale[t, j]:
                assert t > entry and (not check or t == expected)
                value = self.opening[t, j] / cost
                active.update(
                    exit=days[t],
                    net=value - 1,
                    exit_price=self.opening[t, j],
                    hold=t - entry,
                )
                cash *= value
                active = None
                n, w = 1, int(value > 1.0)
            if plan is not None:
                j, cap, s, event = plan
                assert active is None
                if self.accepts(t, j, CAPS[cap]):
                    entry = t
                    active = logs[-1]
                    cost = high = self.opening[t, j]
                    rule = EXITS[s]
                    active.update(entry=days[t], cost=cost, status="成交")
                    peers = self.members[t - 1, j]
                    peers = peers[peers >= 0]
                    assert j not in peers
                    expected = self.sold[event, s] if check else -1
                else:
                    logs[-1].update(
                        status="开盘触线"
                        if np.isfinite(self.gap[t, j])
                        else "晨检或报价不允许"
                    )
                plan = None
            value = cash
            if active:
                px = self.mark[t, j]
                value = cash * px / cost
                high = max(high, px)
                if not active.get("why"):
                    why = signal_reason(
                        self.features,
                        peers,
                        t,
                        j,
                        self.valid,
                        self.index,
                        px,
                        cost,
                        high,
                        t - entry + 1,
                        rule,
                    )
                    if why:
                        active.update(trigger=days[t], why=why)
            elif cash > 0.0:
                r, m, c, s = map(int, route[t])
                j = int(self.picks[r, t]) if r >= 0 else -1
                if self.gates[m, t] and j >= 0:
                    assert self.eligible[t, j]
                    plan = (j, c, s, self.events[r, t])
                    logs.append(
                        dict(
                            signal=days[t],
                            code=self.codes[j],
                            rule=r,
                            market=m,
                            cap=c,
                            sell=s,
                            status="等待开盘",
                            peer_n=int(self.features[t, j, 24]),
                            rho=float(self.features[t, j, 25]),
                            stable=float(self.features[t, j, 26]),
                            core=int(self.features[t, j, 27]),
                            peer_pct=float(self.features[t, j, 28]),
                        )
                    )
            nav.append((days[t], value, n, w))
        if active and check:
            assert expected >= last
        daily = pd.DataFrame(nav, columns=["day", "nav", "n", "w"])
        return daily, pd.DataFrame(logs)

    def benchmark(self):
        """用原始信号与退出日期独立检查 A21337 的报价、风险许可、每日净值。"""
        year = 2022 if self.tag == "recent" else 2018
        filters = [("algo", "==", "A21337"), ("begin", "==", year)]
        daily = pd.read_parquet(REFERENCE / "daily.parquet", filters=filters)
        orders = pd.read_parquet(REFERENCE / "orders.parquet", filters=filters)
        nav = np.ones(len(self.days))
        cash = 1.0
        available = 0
        for tr in orders.itertuples():
            t = self.days.index(tr.signal)
            j = self.codes.index(tr.code)
            assert self.eligible[t, j] and available <= t
            if not self.accepts(t + 1, j, 500 if tr.side == 54 else 0):
                assert not tr.entry
                continue
            assert self.days[t + 1] == tr.entry
            sale = self.days.index(tr.exit)
            assert sale > t + 1 and self.sale[sale, j]
            cost = self.opening[t + 1, j]
            nav[t + 1 : sale] = cash * self.mark[t + 1 : sale, j] / cost
            gain = self.opening[sale, j] / cost
            assert abs(gain - 1 - tr.net) < 1.0e-8
            cash *= gain
            nav[sale:] = cash
            available = sale
        begin = self.days.index(daily.day.iloc[0])
        assert np.allclose(nav[begin:], daily.nav, rtol=1.0e-8, atol=1.0e-9)
        out = daily[["day", "nav", "n", "w"]].copy()
        out[["n", "w"]] = daily[["n", "w"]].diff().fillna(0).astype(int)
        return out, orders


def models():
    data = {}
    for name in ("frozen", "oracle"):
        path = OUT / (name + ".json")
        if path.exists():
            data.update(json.loads(path.read_text(encoding="utf8"))["models"])
    for name in ("wide", "post_wide"):
        path = OUT / (name + ".json")
        if path.exists():
            data[name] = json.loads(path.read_text(encoding="utf8"))["model"]
    for year in range(2023, 2027):
        path = OUT / f"conditional_{year}.json"
        if path.exists():
            data[f"fit{year}"] = json.loads(path.read_text(encoding="utf8"))["model"]
        path = OUT / f"tuned_{year}.json"
        if path.exists():
            data[f"tuned{year}"] = json.loads(path.read_text(encoding="utf8"))["model"]
    return data


def verify_single(summary, target):
    want = np.array([1 + summary["net"], summary["dd"], summary["n"], summary["w"]])
    np.testing.assert_allclose(want, target, atol=1.0e-6, rtol=2.0e-6)


def run():
    tag = "recent"
    sim = Replay(tag)
    tests = models()
    tables = [load(tag, k) for k in ("full", "train")]
    history = []
    signals = []
    rows = []
    for name, model in [("A21337", None)] + list(tests.items()):
        d, q = sim.benchmark() if model is None else sim.run(model)
        if model and "switch" not in model:
            verify_single(stats(d), tables[0][tuple(model["yes"])])
            early, _ = sim.run(model, until="20241231")
            verify_single(stats(early), tables[1][tuple(model["yes"])])
        rows.extend(dict(model=name, **row) for row in periods(d))
        history.append(d.assign(model=name))
        signals.append(q.assign(model=name))
    if "fit2026" in tests:
        from .conditional import walk_route

        d, q = sim.run(None, start="20240101", route=walk_route())
        rows.extend(dict(model="walk", **row) for row in periods(d))
        history.append(d.assign(model="walk"))
        signals.append(q.assign(model="walk"))
        if "tuned2026" in tests:
            d, q = sim.run(None, start="20240101", route=walk_route("tuned"))
            rows.extend(dict(model="tuned_walk", **row) for row in periods(d))
            history.append(d.assign(model="tuned_walk"))
            signals.append(q.assign(model="tuned_walk"))
    frame = pd.DataFrame(rows)
    frame.to_csv(OUT / "results.csv", index=False, encoding="utf-8-sig")
    pd.concat(history).to_csv(OUT / "nav.csv", index=False, encoding="utf-8-sig")
    pd.concat(signals).to_csv(OUT / "orders.csv", index=False, encoding="utf-8-sig")
    print(frame[frame.period.isin(["full", "test"])].round(4).to_string(index=False))


if __name__ == "__main__":
    run()
