"""Offline integration drill for the fixed 456-session direct-auction sample.

Keep every business date ordered, mapping it to a fictitious weekday after the
handoff strictly for temporary file keys. No generated plan leaves the temporary
directory. This checks state transitions and persistence, not when data arrived.
The close uses previously checked panels and eligibility masks. The morning
uses the independent per-security preopen inputs. Labels, network, exchange
calendar, access credentials and actual publication are not part of this test.
"""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import socket

import numpy as np
import pandas as pd

from config import a21337 as cfg
from online.a21337 import (
    archive,
    labels,
    model,
    preopen,
    report,
    risk,
    service,
    snapshot,
)
from online.a21337 import provider as src
from . import morning_clock as mc, settled
from .data import END, OUT, digest, put, read

FIRST = "20250116"
EXPECTED = mc.RELEASE / "matched" / (FIRST + "_" + END)
SAVE = OUT / "book_drill.json"


def disabled(*args, **kwargs):
    raise AssertionError("no network, real publication or real data provider")


class Workbook:
    """The actual table formatter and append/readback procedure use this in-memory transport."""

    def __init__(self):
        self.tabs = {}
        self.writes = 0
        self.repeated = 0

    def ensure_tab(self, token, tok, title, index):
        assert token == tok == "mock" and index == 1
        self.tabs.setdefault(title, [])
        return title

    def read(self, sid, token, tok, ncol, nrow):
        assert token == tok == "mock" and 0 < ncol <= 26 and nrow == 300
        assert all(len(r) == ncol for r in self.tabs[sid])
        return [r.copy() for r in self.tabs[sid][:nrow]]

    def api(self, verb, url, tok, payload):
        assert verb == "PUT" and tok == "mock" and url.endswith("/mock/values")
        table = payload["valueRange"]
        name, rng = table["range"].split("!")
        previous = self.tabs[name]
        assert rng.startswith("A" + str(len(previous) + 1) + ":")
        assert len(table["values"]) == (1 if previous else 2)
        previous.extend([row.copy() for row in table["values"]])
        self.writes += 1
        return {"code": 0}

    def publish(self, data):
        assert data["mode"] == "model" and data["rule"] == cfg.RULE_PROFILE
        assert report.summary(data)
        for table in report.tables(data):
            base = self.writes
            report.append(self, "mock", "mock", *table)
            assert self.writes == base + 1
            report.append(self, "mock", "mock", *table)
            assert self.writes == base + 1
            self.repeated += 1

    def check(self, dates):
        counts = Counter(d[:4] for d in dates)
        for year, n in counts.items():
            for kind in ("晨核", "计划", "漏斗", "持仓"):
                prefix = "morning_" if kind == "晨核" else "plan_"
                table = self.tabs["限价" + kind + year]
                assert len(table) == n + 1
                assert [r[0] for r in table[1:]] == [
                    prefix + d for d in dates if d.startswith(year)
                ]
        assert len(self.tabs) == len(counts) * 4
        assert self.writes == self.repeated == len(dates) * 4


class Drill:
    def __init__(self, root, a, limit):
        self.live = root / "simulation"
        self.cache = root / "cache"
        assert not root.is_relative_to(src.ROOT)
        self.live.mkdir()
        handoff = src.LIVE / f"plan_{cfg.PREVIOUS_DAY}.json"
        (self.live / handoff.name).write_bytes(handoff.read_bytes())
        self.a = a
        selected = np.flatnonzero((a.days >= FIRST) & (a.days <= END))
        assert len(selected) == 456
        self.indices = selected[:limit]
        keys = (
            pd.bdate_range(cfg.EFFECTIVE, periods=len(selected) + 1)
            .strftime("%Y%m%d")
            .tolist()
        )
        self.days = keys[: len(self.indices)]
        self.index = dict(zip(self.days, self.indices, strict=True))
        prior = [cfg.PREVIOUS_DAY] + keys
        self.cal = {
            d: dict(day=d, previous=prior[i], next=prior[i + 2])
            for i, d in enumerate(self.days)
        }
        self.manifest = read(mc.RELEASE / "independent/manifest.json")
        self.stocks = pd.read_pickle(mc.MASTER)["stocks"]
        self.sheet = Workbook()
        self.prices = []
        self.screen = risk.screen
        self.receipts = []
        self.raw_day = None

    def prepare(self, day, last):
        """Only the planned symbol and the three independent morning tables are visible."""
        self.raw_day = None
        if not (last["has_buy"] or last["has_sell"]):
            return
        i = self.index[day]
        original = str(self.a.days[i])
        if last["has_buy"]:
            (order,) = last["orders"]
            code = order["code"]
            reason = ""
        else:
            (pos,) = last["account"]["positions"]
            code = pos["code"]
            reason = pos["exit_reason"]
        job = mc.Instruction(
            str(self.a.days[i - 1]), original, code, last["side"], reason=reason
        )
        (market, listed, ended), inputs, releases = mc.clipped(
            mc.RELEASE, self.manifest, self.stocks, job
        )
        assert market == "主板" and listed < original and not ended
        fields = {}
        for key, rows in inputs.items():
            assert all(
                row["trade_date"] == original and set(row) == mc.SOURCES[key]
                for row in rows
            )
            data = [
                {**row, "trade_date": day}
                for row in rows
                if key != "suspend_d" or row["suspend_type"] == "S"
            ]
            fields[key] = pd.DataFrame(
                data, columns=sorted(mc.SOURCES[key]), index=[code] * len(data)
            )
        self.raw_day = (day, code, fields, listed)
        assert all(ann <= original for ann, _ in releases)
        self.unlocks = [
            (code, day, src.add(day, (src.date(target) - src.date(original)).days))
            for _, target in releases
            if original <= target <= src.add(original, cfg.UNLOCK_DAYS)
        ]

    def field(self, pro, day, key, *args, **kwargs):
        assert pro is self and day == self.raw_day[0]
        return self.raw_day[2][key].copy()

    def master(self, pro, day):
        assert pro is self and day == self.raw_day[0]
        _, code, _, listed = self.raw_day
        return pd.DataFrame(
            [dict(name=code, list_date=listed, delist_date="")], index=[code]
        )

    def feed(self, pro, cal, phase, cache, codes):
        day, code, _, _ = self.raw_day
        assert pro is self and phase == "morning" and cal["day"] == day
        assert cache == self.cache and codes == [code]
        return risk.merge_issuer(
            dict(
                day=day,
                through=day,
                phase=phase,
                manual_reviews=[],
                news=[],
                unlocks=[],
            ),
            dict(code=code, day=day, news=[], unlocks=self.unlocks),
        )

    def screening(self, feed):
        if feed["phase"] == "morning":
            seed = dict(asof=cfg.PREVIOUS_DAY, cases=[], windows=[], unlocks=[])
            return self.screen(feed, seed=seed)
        assert feed["phase"] == "close"
        return dict(blocked={c: ["历史风险掩码"] for c in feed["blocked"]}, pending={})

    def inputs(self, day):
        a = self.a
        t = self.index[day]
        m = a.market.iloc[t]
        market = dict(
            above20=float(m.above20),
            advance=float(m.advance),
            market_vol=float(m.market_vol),
            sentiment=int(m.score),
            limit_up=int(m["count"]),
        )
        panel = model.Panel(
            day, a.codes, a.codes, a.features[t], a.valid[t], None, market
        )
        blocked = a.codes[a.valid[t] & ~a.eligible[t]].tolist()
        feed = dict(
            phase="close", day=day, through=self.cal[day]["next"], blocked=blocked
        )
        frame = pd.DataFrame(
            dict(
                open=a.open[t] / 100,
                high=a.high[t] / 100,
                low=a.low[t] / 100,
                close=np.round(a.features[t, :, 8].astype(float), 2),
                adj_factor=a.factor[t],
                pre_close=a.ref[t] / 100,
                down_limit=a.floor[t] / 100,
                up_limit=a.ceil[t] / 100,
                halted=(a.open[t] <= 0)
                | ((a.floor[t] < a.open[t]) & (a.open[t] <= a.ceil[t]) & ~a.sale[t]),
                st=~a.valid[t] & ~a.allowed[t],
            ),
            index=a.codes,
        )
        frame.loc[a.open[t] <= 0, ["open", "close"]] = np.nan
        proof = dict(
            source="simulated_stk_auction",
            matched=a.codes[a.auction[t]].tolist(),
            warning="",
        )
        sig = archive.hash_record(
            dict(original=str(a.days[t]), market=market, feed=feed)
        )
        return snapshot.Inputs({day: frame}, panel, None, feed, proof, sig)

    def collect(self, pro, cal, cache, *, previous):
        assert (
            pro is self and cache == self.cache and previous["date"] == cal["previous"]
        )
        return self.inputs(cal["day"])

    def reopen(self, cache, day):
        assert cache == self.cache
        return self.cal[day], self.inputs(day)

    def invoke(self, day, kind):
        ts = "092110" if kind == "morning" else "200910"
        timestamp = datetime.strptime(day + ts, "%Y%m%d%H%M%S").replace(tzinfo=src.SH)
        return service.execute(
            kind,
            day,
            cache=self.cache,
            live=self.live,
            pro=self,
            now=lambda: timestamp,
            publish=self.sheet.publish,
        )

    def run(self):
        with ExitStack() as env:
            for module, name, fn in (
                (src, "client", disabled),
                (src, "query", disabled),
                (report, "publish", disabled),
                (src, "calendar", lambda pro, day: self.cal[day]),
                (src, "master", self.master),
                (src, "one_day", self.field),
                (preopen, "refreshed", self.field),
                (risk, "load_risk", self.feed),
                (risk, "screen", self.screening),
                (snapshot, "collect", self.collect),
                (snapshot, "reopen", self.reopen),
                (model, "build", lambda cal, raw, master, *args, **kwargs: master),
                (labels, "describe", lambda panel: {}),
            ):
                env.enter_context(patch.object(module, name, fn))
            last = archive.handoff(self.live)
            for i, day in enumerate(self.days):
                self.prepare(day, last)
                morning = self.invoke(day, "morning")
                for x in morning["decisions"] + morning["exits"]:
                    assert x.get("approved", x.get("submit"))
                    self.prices.append(
                        (
                            str(self.a.days[self.index[day]]),
                            x["code"],
                            "buy" if "approved" in x else "sell",
                            x["limit_fen"],
                        )
                    )
                last = self.invoke(day, "plan")
                book = last["account"]
                self.receipts.append(
                    (
                        str(self.a.days[self.index[day]]),
                        book["nav"],
                        book["cash"],
                        len(book["positions"]),
                        book["closed"],
                        book["won"],
                        book["drawdown"],
                        last["code"],
                    )
                )
                if (i + 1) % 50 == 0:
                    print("sealed in temporary directory", i + 1, flush=True)
            self.sheet.check(self.days)
            before = {p: digest(p) for p in self.live.rglob("*") if p.is_file()}
            self.raw_day = None
            result = service.audit(live=self.live, cache=self.cache)
            assert before == {p: digest(p) for p in self.live.rglob("*") if p.is_file()}
        return self.compare(result)

    def compare(self, audit):
        """Open reference decisions, prices and outcomes only after the isolated audit."""
        keys = ["day", "nav", "cash", "hold", "closed", "won", "dd", "code"]
        frame = pd.DataFrame(self.receipts, columns=keys)
        ledger = pd.read_csv(EXPECTED / "daily.csv", dtype={"day": str}).iloc[
            : len(frame)
        ]
        assert frame.day.tolist() == ledger.day.tolist()
        original = pd.read_csv(
            EXPECTED / "orders.csv", dtype=str, keep_default_na=False
        )
        calls = dict(zip(original.signal, original.code, strict=True))
        assert frame.code.tolist() == [calls.get(d, "") for d in frame.day]
        # Daily.csv counts only that day's sales and wins. The production account
        # carries both totals forward from the original handoff.
        ledger = ledger.copy()
        ledger[["closed", "won"]] = ledger[["closed", "won"]].cumsum()
        check = keys[1:-1]
        error = float(
            np.max(np.abs(frame[check].to_numpy() - ledger[check].to_numpy()))
        )
        assert error < 1e-10, error
        quoted = pd.read_csv(mc.RELEASE / "preopen_quotes.csv", dtype=str)
        orders = quoted.loc[
            (quoted["mode"] == "matched")
            & (quoted.start == FIRST)
            & quoted.day.isin(frame.day)
        ]
        assert self.prices == [
            (r.day, r.code, r.side, int(r.bid_or_ask)) for r in orders.itertuples()
        ]
        assert (
            audit["replayed"]
            == audit["verified_mornings"]
            == audit["verified_plans"]
            == len(frame)
        )
        assert audit["confirmed_dispatches"] == len(self.prices)
        assert not audit["missing_dispatches"] and not audit["pending_morning"]
        perf = audit["performance"]
        total = perf["total"]
        assert not perf["missing_required_mornings"] and not perf["deferred_sale_dates"]
        assert total["closed"] == int(ledger.closed.iloc[-1]) and total["won"] == int(
            ledger.won.iloc[-1]
        )
        assert abs(total["max_drawdown"] - float(ledger.dd.max())) < 1e-11
        assert abs(total["cumulative_return"] + 1 - float(ledger.nav.iloc[-1])) < 1e-11
        assert sum(v["trading_days"] for v in perf["annual"].values()) == len(frame)
        assert len(perf["annual"]) * 4 == len(self.sheet.tabs)
        return dict(
            profile=cfg.RULE_PROFILE,
            fingerprint=cfg.FINGERPRINT,
            start=frame.day.iloc[0],
            end=frame.day.iloc[-1],
            days=len(frame),
            simulated_file_dates=True,
            real_dispatches=0,
            real_feishu_writes=0,
            precomputed_features_and_vetoes=True,
            labels_simulated=True,
            dispatches=len(self.prices),
            buys=total["model_buys"],
            unfilled=total["unfilled"],
            closed=total["closed"],
            won=total["won"],
            gain=total["cumulative_return"],
            drawdown=total["max_drawdown"],
            maximum_daily_error=error,
            simulated_annual_tabs=len(self.sheet.tabs),
            simulated_rows=self.sheet.writes,
            idempotent_retries=self.sheet.repeated,
            offline_recomputed=audit["replayed"],
            files_unchanged=True,
            daily_sha=digest(EXPECTED / "daily.csv"),
            orders_sha=digest(EXPECTED / "orders.csv"),
        )


def run(limit=456):
    assert 1 <= limit <= 456
    with (
        TemporaryDirectory(prefix="a21337_chain_") as tmp,
        patch.object(socket.socket, "connect", disabled),
        patch.object(socket, "getaddrinfo", disabled),
        patch.object(src, "client", disabled),
    ):
        a, *_ = settled.context(False)
        result = Drill(Path(tmp).resolve(), a, limit).run()
    assert not Path(tmp).exists()
    if limit == 456:
        assert (
            result["dispatches"] == 63
            and result["won"] == 23
            and result["closed"] == 31
        )
        put(SAVE, result)
    print(result, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=456)
    run(parser.parse_args().limit)
