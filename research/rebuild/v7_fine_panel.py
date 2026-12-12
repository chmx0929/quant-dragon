"""Same-taxonomy daily and end-snapshot fine industries, with dated proxy decisions."""
from bisect import bisect_right

import numpy as np

from datahub import v7_pit


class FinePanel:
    def __init__(self, source, days, codes, etf, close, pct, amount, board_ok,
                 fine_dir=v7_pit.FINE, proxy_dir=v7_pit.PROXIES, proxy_mode="observed", cutoff=None):
        if source not in {"fine-static", "fine-pit"} or proxy_mode not in {"static", "observed"}:
            raise ValueError(f"Unsupported fine-industry source {source!r} or proxy mode {proxy_mode!r}")
        self.codes = np.asarray(codes, dtype=object)
        col = {c:j for j,c in enumerate(codes)}
        group_ids = {}
        labels = []
        def group(name):
            if name not in group_ids:
                group_ids[name] = len(labels)
                labels.append(name)
            return group_ids[name]
        assignment = np.full(close.shape, -1, np.int16)
        missing = []
        carried = {}
        static = v7_pit.query_fine(days[-1], fine_dir)[0] if source == "fine-static" else None
        if source == "fine-static" and static is None:
            raise ValueError("Static comparison requires the endpoint's dated listing")
        for i,d in enumerate(days):
            mapping, meta = (static, {}) if source == "fine-static" else v7_pit.query_fine(d,fine_dir)
            if mapping is None:
                missing.append(d)
                mapping, earlier = v7_pit.prior_fine(d, fine_dir)
                if mapping is None:
                    continue
                carried[d] = dict(effective=earlier["effective"],reason=meta.get("quality","unavailable"))
            for code, name in mapping.items():
                if code in col:
                    assignment[i,col[code]] = group(name)
        history = v7_pit.proxy_history(proxy_dir, days[-1], cutoff=cutoff)
        stamps = sorted(history)
        by_code = {v["code"]:v for v in etf.values()}
        current = {s:v["code"] for s,v in etf.items()}
        self.quotes, self.sectors, self.columns = {},{},{}
        self.assignment = assignment.copy()
        self.groups = {}
        self.industry = {}
        self.active = {}
        missing_quote = set()
        eligible = np.isfinite(close) & np.asarray(board_ok)
        next_proxy_id = len(labels)
        states = []
        for day in days:
            pos = bisect_right(stamps,day)
            states.append(current if proxy_mode == "static" else history[stamps[pos-1]]["mapping"] if pos else {})
        for sid,s in enumerate(labels):
            mask = assignment == sid
            js = np.flatnonzero(mask.any(axis=0))
            raw_codes = self.codes[js].tolist()
            # Use only same-day constituents for both the return and traded amount.
            selected = mask[:,js]
            rets = np.where(selected,pct[:,js],np.nan)
            valid = np.isfinite(rets)
            n = valid.sum(axis=1)
            r = np.divide(np.nansum(rets,axis=1),n,out=np.full(len(days),np.nan),where=n>0)
            am = np.nansum(np.where(selected,amount[:,js],np.nan),axis=1)
            am[n==0] = np.nan
            level = np.cumprod(1+np.nan_to_num(r)/100)
            level[n==0] = np.nan
            self.groups[s] = sid
            self.industry[s] = s
            self.sectors[s],self.columns[s] = raw_codes,js
            self.quotes[s] = dict(dates=days,close=level,pct=r,amount=am)
            for fund in sorted({state[s] for state in states if s in state}):
                quote = v7_pit.proxy_quote(fund, by_code, proxy_dir)
                if not quote or not len(quote.get("dates", ())):
                    missing_quote.add(fund)
                    continue
                name = f"{s} [ETF {fund}]"
                idx = next_proxy_id
                next_proxy_id += 1
                self.groups[name] = idx
                self.industry[name] = s
                self.quotes[name], self.sectors[name], self.columns[name] = quote,raw_codes,js
                first_quote = min(quote["dates"])
                active = np.array([m.get(s) == fund and d >= first_quote for m,d in zip(states,days)])
                use = np.ix_(active,js)
                self.assignment[use] = np.where(selected[active],idx,self.assignment[use])
        self.names = {value: key for key, value in self.groups.items()}
        for name, idx in self.groups.items():
            self.active[name] = (self.assignment[:, self.columns[name]] == idx).sum(axis=1) >= 5
        denom = int(np.sum(eligible))
        self.coverage = dict(source=source, industry_source="Tushare.bak_basic",proxy_mode=proxy_mode,
                             proxy_first_observed=min(stamps,default=None), missing_fine_days=missing,
                             carried_fine_days=carried,
                             groups=len(self.sectors), missing_proxy_quotes=sorted(missing_quote),
                             proxy_stock_days=int(np.sum((self.assignment>=len(labels))&eligible)),
                             quoted_board_stock_days=denom,assigned_stock_days=int(np.sum((assignment>=0)&eligible)),
                             assigned_pct=round(100*np.sum((assignment>=0)&eligible)/max(1,denom),2))

    def members(self, sector, i):
        js = self.columns[sector]
        return self.codes[js[self.assignment[i,js] == self.groups[sector]]]

    def sector_at(self, i, j):
        return self.names.get(self.assignment[i, j])
