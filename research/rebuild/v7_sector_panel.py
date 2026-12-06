"""Dated sector assignments for v7 research. Production continues to use its industry map."""
from bisect import bisect_left
from collections import defaultdict
from pathlib import Path
import os
import pickle

import numpy as np


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SNAPSHOT = ROOT / "data/backtest/cache/v7_sector_comparison.pkl"
PUBLISHED_SNAPSHOT = DEFAULT_SNAPSHOT.with_name("v7_sector_comparison_qfq.pkl")
SNAPSHOT = Path(os.environ.get("V7_SECTOR_SNAPSHOT") or
                (PUBLISHED_SNAPSHOT if PUBLISHED_SNAPSHOT.is_file() else DEFAULT_SNAPSHOT))
SOURCES = ("sw1-pit", "sw1-static", "sw2-pit", "sw2-etf-pit", "theme-etf")
# Crosswalk chosen by business coverage, independent of returns. Unmatched groups keep the SW index.
SW2_FUNDS = {
    "电子 / 消费电子": "159732.SZ",
    "通信 / 通信设备": "515880.SH",
    "电力设备 / 光伏设备": "515790.SH",
    "电力设备 / 电池": "159755.SZ",
    "医药生物 / 中药Ⅱ": "560080.SH",
    "非银金融 / 证券Ⅱ": "159842.SZ",
}


class SectorPanel:
    def __init__(self, source, days, codes, industry, industry_etf, close, board_ok):
        if not SNAPSHOT.exists():
            raise FileNotFoundError("先运行 python scripts/compare_v7_sectors.py fetch")
        snapshot = pickle.loads(SNAPSHOT.read_bytes())
        if days[0] < snapshot["start"] or days[-1] > snapshot["end"]:
            raise ValueError("研究日期超出板块数据快照")
        self.quotes = {}
        self.groups = {}
        self.codes = np.asarray(codes, dtype=object)
        self.assignment = np.full((len(days), len(codes)), -1, dtype=np.int16)
        col = {code: j for j, code in enumerate(codes)}
        self.sectors = defaultdict(list)
        if source == "theme-etf":
            self.quotes.update(industry_etf)
            self.quotes.update(snapshot.get("industry_quote_overrides", {}))
            for code in codes:
                name = industry.get(code)
                if name:
                    self.assignment[:, col[code]] = self._group(name)
                    # Preserve original members for proxy construction, including equal-weight sectors.
                    self.sectors[name].append(code)
            # Split existing industries; choose the smallest eligible subtheme when memberships overlap.
            # Keep the parent group until its alternative ETF has 56 observed sessions.
            by_parent = defaultdict(list)
            for theme, info in snapshot["themes"].items():
                members = sorted(set(info["members"]).intersection(col, industry))
                for code in members:
                    by_parent[industry[code], theme].append(code)
            for (parent, theme), members in sorted(by_parent.items(), key=lambda kv: (-len(kv[1]), kv[0])):
                if len(members) < 5:
                    continue
                fund = snapshot["themes"][theme]["etf"]
                quote = snapshot["funds"][fund]
                if len(quote["dates"]) < 56 or industry_etf.get(parent, {}).get("code") == fund:
                    continue
                name = parent + " / " + theme
                self.quotes[name] = quote
                self.sectors[name] = members
                first = bisect_left(days, quote["dates"][55])
                self.assignment[first:, [col[c] for c in members]] = self._group(name)
        else:
            level = 2 if source.startswith("sw2-") else 1
            self.quotes = dict(snapshot["sw_quotes"])
            potential = defaultdict(set)
            for code, l1, l2, begin, end in snapshot["membership"]:
                group = l2 if level == 2 else l1
                if code not in col or not begin or group not in self.quotes:
                    continue
                if source == "sw1-static":
                    if not (begin <= days[-1] and (not end or days[-1] < end)):
                        continue
                    lo, hi = 0, len(days)
                else:
                    lo = bisect_left(days, begin)
                    hi = bisect_left(days, end) if end else len(days)
                if lo >= hi:
                    continue
                sid = self._group(group)
                arr = self.assignment[lo:hi, col[code]]
                # Multiple records in the same L1 are normal; conflicting industries stay unknown.
                arr[:] = np.where((arr == -1) | (arr == sid), sid, -2)
                potential[group].add(code)
            self.sectors = {s: sorted(cs) for s, cs in potential.items()}
            if source == "sw2-etf-pit":
                for group, fund in SW2_FUNDS.items():
                    if group not in self.sectors:
                        continue
                    quote = snapshot["funds"][fund]
                    if len(quote["dates"]) < 56:
                        continue
                    label = f"ETF·{group}"
                    first = bisect_left(days, quote["dates"][55])
                    active = self.assignment[first:]
                    active[active == self.groups[group]] = self._group(label)
                    self.sectors[label] = self.sectors[group]
                    self.quotes[label] = quote
        self.columns = {s: np.asarray([col[c] for c in cs], dtype=int) for s, cs in self.sectors.items()}
        eligible = np.isfinite(close) & np.asarray(board_ok)
        denominator = int(eligible.sum())
        known = self.assignment >= 0
        self.coverage = {
            "groups": len(self.sectors), "snapshot_asof": snapshot["fetched_at"],
            "quoted_board_stock_days": denominator,
            "assigned_stock_days": int((known & eligible).sum()),
            "ambiguous_stock_days": int(((self.assignment == -2) & eligible).sum()),
            "assigned_pct": round(100 * (known & eligible).sum() / max(1, denominator), 2),
        }
        if "fund_price_basis" in snapshot:
            self.coverage["fund_price_basis"] = snapshot["fund_price_basis"]
        if source in ("theme-etf", "sw2-etf-pit"):
            overlay = [i for s, i in self.groups.items()
                       if (s.startswith("ETF·") if source == "sw2-etf-pit" else " / " in s)]
            self.coverage["overlay_pct"] = round(100 * (np.isin(self.assignment, overlay) & eligible).sum() / max(1, denominator), 2)

    def _group(self, name):
        if name not in self.groups:
            self.groups[name] = len(self.groups)
        return self.groups[name]

    def members(self, sector, i):
        columns = self.columns[sector]
        return self.codes[columns[self.assignment[i, columns] == self.groups[sector]]]
