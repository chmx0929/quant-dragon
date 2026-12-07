"""Cartesian V7 exit research on the frozen 2022–2026 daily tape.

For OR exits the first signal on a lot is the minimum of the first dates on
its enabled rules. Compute those atomic dates once and match the sale on the
next executable open, including retries. Closing signals never use a later bar.
"""
from __future__ import annotations

import itertools
import pickle
from collections import defaultdict
from functools import cached_property
from pathlib import Path

import numpy as np

from engine.v7_execution import PriceScale, sell_price
from engine.v7_exit import quote_price
from engine.v7_limits import DailyPriceBounds
from engine.v7_universe import load_master, stock_name
from research.rebuild import v7_ma_exit as ma
from research.rebuild.v7_ma_joint import CUTOFF


WINDOWS = ((5, 10, 20), (5, 20, 60))
ALIGN = {scope: {f"{scope}_{kind}_{s}_{m}_{l}": ((s, m, l), kind)
                 for (s, m, l), kind in itertools.product(WINDOWS, ("bear", "lost_bull"))}
         for scope in ("stock", "sector")}
ATOMS = (*ma.RULES, "sector_weak_3", *ALIGN["stock"], *ALIGN["sector"])
BASELINE = "m63_w2__off__off"


def profiles():
    """A disabled weak-day rule has no threshold dimension."""
    result = {}
    for mask in range(64):
        enabled = tuple(rule for i, rule in enumerate(ma.RULES) if mask & (1 << i))
        for weak in ((2, 3) if "sector_weak" in enabled else (0,)):
            rules = tuple("sector_weak_3" if r == "sector_weak" and weak == 3 else r for r in enabled)
            for stock, sector in itertools.product(("off", *ALIGN["stock"]), ("off", *ALIGN["sector"])):
                name = f"m{mask:02d}_w{weak}__{stock}__{sector}"
                result[name] = rules + tuple(r for r in (stock, sector) if r != "off")
    return result


def rule_label(atom):
    # Engine reports the triggered family; the threshold is in the profile.
    return "sector_weak" if atom == "sector_weak_3" else atom


class OfficialExit:
    """Direct topdown_v9 verification; pass required_overrides to kernel_args."""
    reason = staticmethod(ma.OfficialExit.reason)

    def __init__(self, name):
        self.slug = name
        self.rules = profiles()[name]
        self.profile = dict(active=list(self.rules))
        self.required_overrides = {"sec_weak_days": 3 if "sector_weak_3" in self.rules else 2}
        self.enabled = set(map(rule_label, self.rules))
        self.aligned = {s: next((r for r in self.rules if r in ALIGN[s]), None) for s in ALIGN}
        self.cache = {}

    def decide(self, i, code, sector, stock_close, sector_close, ordinary, market, hold):
        hits = [r for r in ordinary if r in self.enabled]
        for scope, ident, values in (("stock", code, stock_close), ("sector", sector, sector_close)):
            atom = self.aligned[scope]
            if atom and values is not None:
                key = (scope, ident)
                if key not in self.cache:
                    window, kind = ALIGN[scope][atom]
                    self.cache[key] = ma.indicators(values, window)[kind]
                if self.cache[key][i]:
                    hits.append(atom)
        if market and "market_break" in self.enabled:
            return ["market_break", *hits]
        return [] if hold else hits


class ExitGrid:
    baseline = BASELINE

    def __init__(self, tape_path=ma.TAPE, market=None, keys=None):
        """A custom tape needs closed/open lists of actual fills, keyed uniquely by date/code.

        Pass the unmodified contents of ma.MARKET when reusing an in-memory market.
        keys, if supplied, may include unfilled orders; their endpoint stays -1.
        """
        tape = tape_path if isinstance(tape_path, dict) else ma.f.read(Path(tape_path))
        with ma.panel_path().open("rb") as handle:
            panel = pickle.load(handle)
        if (tape.get("missing_bounds") or panel["market_sha"] != ma.MARKET_SHA
                or ma.digest(ma.MARKET) != ma.MARKET_SHA or ma.digest(ma.BASE) != panel["base_sha"]
                or tape.get("cache_sha256", ma.MARKET_SHA) != ma.MARKET_SHA
                or tape.get("industry_etf", panel["industry"]["sha256"]) != panel["industry"]["sha256"]):
            raise ValueError("Incompatible inputs or missing entry limits")
        base = ma.f.read(ma.BASE)
        ma.validate(base)
        if market is None:
            with ma.MARKET.open("rb") as handle:
                market = pickle.load(handle)
        self.days = list(panel["days"])
        self.specs = profiles()
        self.index = {d: i for i, d in enumerate(self.days)}
        self.cuts = np.array([self.index[d] for d in CUTOFF])
        wanted = None if keys is None else set(keys)
        rr = {(row["buy_day"], row["code"]): row.get("rr") for row in tape.get("rows", [])}
        self.source = []
        self.row_for_key = {}
        groups = defaultdict(list)
        for record in itertools.chain(tape["closed"], tape["open"]):
            key = record["d"], record["c"]
            if wanted is not None and key not in wanted:
                continue
            if key in self.row_for_key:
                raise ValueError(f"Duplicate filled lot {key}")
            idx = len(self.source)
            self.row_for_key[key] = idx
            self.source.append(dict(c=key[1], d=key[0], t=record["t"], sector=record["sector"],
                                    entry_px=record["entry_px"], rr=record.get("rr", rr.get(key))))
            groups[key[1], record["sector"]].append(idx)
        n = len(self.days)
        size = len(self.source)
        self.entry_days = np.array([self.index[r["d"]] for r in self.source], dtype=np.int32)
        self.entry_px = np.array([r["entry_px"] for r in self.source])
        self.first = np.full((len(ATOMS), size), n, dtype=np.int32)
        self.exit_day = self.first.copy()
        self.exit_px = np.full(self.first.shape, np.nan)
        self.mark_px = np.tile(self.entry_px, (len(CUTOFF), 1))
        self.last_mark = self.entry_days.copy()
        self.closes = {}
        bounds = DailyPriceBounds(self.days[0], self.days[-1])
        scale = PriceScale(ma.MARKET, ma.ROOT / "data/adj/adj_factor.pkl")
        master = load_master(self.days[-1])
        params = base["meta"]["params"]
        market_hit = panel["index"] < panel["index_ma"]
        prior = [panel["sentiment"].get(self.days[max(0, i-1)], -1) for i in range(n)]
        lock = (panel["index"] >= panel["index_ma"]) & (np.array(prior) > params["sent_hold"])
        false = np.zeros(n, dtype=bool)
        sector_cache = {}
        for (code, sector), members in groups.items():
            if sector not in sector_cache:
                weak = panel["sec_weak"].get(sector, np.zeros(n))
                sector_close = panel["sec_close"].get(sector)
                sector_cache[sector] = {
                    "sector_weak": weak >= 2, "sector_weak_3": weak >= 3,
                    "sector_dump": panel["sec_dump"].get(sector, false),
                    "sector_drop": (panel["sec_ret"][sector]*100 < params["exit_sec_drop"]
                                    if sector in panel["sec_ret"] else false),
                    **self._alignment("sector", sector_close, false)}
            bars = [market[day].get(code) or {} for day in self.days]
            close = np.array([quote_price(bar) for bar in bars])
            raw = np.array([bar.get("close") for bar in bars], dtype=float)
            self.closes[code] = raw
            pct = np.array([bar.get("pct_chg") for bar in bars], dtype=float)
            amount = np.array([float(bar.get("amount") or np.nan)*1000 for bar in bars])
            mean = ma.prior_five(amount)
            signals = dict(market_break=market_hit, stock_break_ma5=close < ma.prior_five(close),
                           stock_dump=(np.isfinite(close) & (pct < 0) & (mean > 0)
                                       & (amount > params["dump_vol_mult"] * mean)),
                           **sector_cache[sector], **self._alignment("stock", raw, false))
            cols = np.array(members)
            starts = self.entry_days[cols]
            marks = np.flatnonzero(np.isfinite(raw) & (raw > 0))
            for ci, cut in enumerate(self.cuts):
                before = marks.searchsorted(cut, side="right")
                if before:
                    last = marks[before-1]
                    valid = cols[starts <= last]
                    self.mark_px[ci, valid] = raw[last]
                    if ci == len(self.cuts) - 1:
                        self.last_mark[valid] = last
            for ai, atom in enumerate(ATOMS):
                signal = signals[atom]
                hits = np.append(np.flatnonzero(signal if atom == "market_break" else signal & ~lock), n)
                self.first[ai, cols] = hits[hits.searchsorted(starts)]
            # Only first eligible signals can win a configuration. Matching them once
            # per instrument/sector also guarantees identical fills on simultaneous hits.
            dates = np.unique(self.first[:, cols])
            day_lookup = np.full(n + 1, n, dtype=np.int32)
            price_lookup = np.full(n + 1, np.nan)
            for signal_day in dates[dates < n]:
                for j in range(signal_day + 1, n):
                    date = self.days[j]
                    quote = bounds.quote(code, date, bars[j])
                    price = sell_price(quote, code=code, date=date, name=stock_name(master, code, date),
                                       scale=scale(code, date))
                    if price is not None:
                        day_lookup[signal_day], price_lookup[signal_day] = j, price
                        break
            self.exit_day[:, cols] = day_lookup[self.first[:, cols]]
            self.exit_px[:, cols] = price_lookup[self.first[:, cols]]
        if bounds.missing:
            raise ValueError(f"Missing official sale limits {sorted(bounds.missing)[:10]}")
        self._ids = None

    @staticmethod
    def _alignment(scope, close, false):
        if close is None:
            return dict.fromkeys(ALIGN[scope], false)
        by_window = {w: ma.indicators(close, w) for w in WINDOWS}
        return {k: by_window[w][kind] for k, (w, kind) in ALIGN[scope].items()}

    @cached_property
    def marks(self):
        """Close-only market for independent daily NAV verification."""
        table = {d: {} for d in self.days}
        for code, closes in self.closes.items():
            for idx in np.flatnonzero(np.isfinite(closes) & (closes > 0)):
                table[self.days[idx]][code] = {"close": closes[idx]}
        return table

    def _outcomes(self, name):
        atoms = np.array([ATOMS.index(r) for r in self.specs[name]], dtype=int)
        if not len(atoms):
            never = np.full(len(self.source), len(self.days), dtype=np.int32)
            return atoms, never, never, np.full(len(never), np.nan)
        rows = np.arange(len(self.source))
        first = atoms[self.first[atoms].argmin(axis=0)]
        return atoms, self.first[first, rows], self.exit_day[first, rows], self.exit_px[first, rows]

    def endpoint(self, name, ids, fee):
        """Same interface and net NAV as v7_ma_joint.endpoint_terms, vectorized by lot."""
        if self._ids is not ids:
            pairs = [(i, self.row_for_key[k]) for k, i in ids.items() if k in self.row_for_key]
            self._targets = np.array([i for i, _ in pairs], dtype=int)
            self._lot_rows = np.array([j for _, j in pairs], dtype=int)
            self._ids = ids
        target, rows = self._targets, self._lot_rows
        _, _, day, price = self._outcomes(name)
        departure = np.full(len(ids)+1, -1, dtype=np.int32)
        departure[target] = day[rows]
        net = price[rows] / self.entry_px[rows] * (1-fee/100)
        terms = np.zeros((len(ids)+1, len(self.cuts)*3))
        for i, cut in enumerate(self.cuts):
            closed = day[rows] <= cut
            opened = (self.entry_days[rows] <= cut) & ~closed
            terms[target[closed], 3*i] = np.log(net[closed])
            terms[target[closed], 3*i+1] = 1
            terms[target[closed], 3*i+2] = net[closed] > 1
            terms[target[opened], 3*i] = np.log(self.mark_px[i, rows[opened]] / self.entry_px[rows[opened]]
                                                  * np.sqrt(1-fee/100))
        return departure, terms

    def lots(self, name, keys=None):
        atoms, signal, departure, prices = self._outcomes(name)
        result = {}
        n = len(self.days)
        keys = self.row_for_key.keys() if keys is None else keys
        for key in keys:
            row = self.row_for_key.get(key)
            if row is None:
                continue
            record = self.source[row].copy()
            hits = ([] if signal[row] == n else
                    [rule_label(ATOMS[a]) for a in atoms if self.first[a, row] == signal[row]])
            record.update(exit_signal_date=self.days[signal[row]] if hits else None, exit_rules=hits)
            if departure[row] == n:
                record.pop("rr")
                record.update(mark_date=self.days[self.last_mark[row]], mark_px=float(self.mark_px[-1, row]))
            else:
                price = float(prices[row])
                record.update(x=self.days[departure[row]], exit_px=price, exit_time="09:30", weight=1.,
                              why=OfficialExit.reason(hits), ret=round((price/record["entry_px"]-1)*100, 3))
            result[key] = record
        return result
