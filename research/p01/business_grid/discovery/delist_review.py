"""独立核对曾跌至净值零的模型观察账户，区分卖出信号、排队等待和退市估值。"""

from types import SimpleNamespace
import numpy as np
import pandas as pd
from . import guard_allocation as ga, guard_models as gm, order_audit as oa
from .common import init, table, digest, dump
from ..settings import require

FOLDER = ga.DIR / "delist"
OFFICIAL = {
    "600321.SH": "https://www.sse.com.cn/disclosure/announcement/listing/stock/c/c_20240620_10759044.shtml",
    "002505.SZ": "https://www.szse.cn/disclosure/notice/company/t20240809_608621.html",
    "002610.SZ": "https://www.szse.cn/disclosure/notice/company/t20240801_608432.html",
}


def audit(b, raw):
    with np.load(ga.DIR / "recent/history.npz") as x:
        final = x["nav"]
    p = b.a.p
    loss = []
    sessions = []
    for k in np.flatnonzero(final[:, -1] <= 0):
        h, tickets = b.recheck(np.full(b.size[1], k, np.int32), miss=True)
        require(np.allclose(h.nav, final[k]), "净值发生变化")
        zero = tickets[tickets.net <= -1.0 + 1.0e-12]
        require(len(zero) == 1, "未找到归零事件")
        r = zero.iloc[0]
        purchase = SimpleNamespace(**r.to_dict())
        purchase.exit_signal = purchase.exit = ""
        buy = oa.check_ticket(b.a, raw, purchase)
        date = p.pos[r.entry]
        signal = p.pos[r.exit_signal]
        end = p.pos[r.exit]
        j = int(r.j)
        require(
            buy["decision"] == "成交"
            and date <= signal < end
            and p.delisted[end, j]
            and not p.delisted[end - 1, j]
            and final[k, end - b.a.begin] == 0,
            "开仓日期或退市时点错误",
        )
        days = np.arange(date + 1, end)

        def usable(u):
            px, lo, hi = (
                raw["open"][u, j],
                raw["down_limit"][u, j],
                raw["up_limit"][u, j],
            )
            return not p.halted[u, j] and 0 < lo < px <= hi < 99999

        before = [int(u) for u in days if u <= signal and usable(u)]
        after = [int(u) for u in days if u > signal and usable(u)]
        require(not after, "卖出触发后仍有可成交开盘")
        for u in days:
            px, lo = raw["open"][u, j], raw["down_limit"][u, j]
            sessions.append(
                dict(
                    expert=k,
                    code=r.code,
                    day=p.days[u],
                    pending=u > signal,
                    opened=px,
                    low_limit=lo,
                    halted=bool(p.halted[u, j]),
                    possible=usable(u),
                )
            )
        streak = 0
        t0 = p.pos[r.signal]
        for day in range(t0, -1, -1):
            if np.isfinite(p.close[day, j]):
                if p.close[day, j] >= 1:
                    break
                streak += 1
        loss.append(
            dict(
                expert=k,
                origin=b.book.kind.iat[k],
                code=r.code,
                signal=r.signal,
                entry=r.entry,
                on_board=buy["name"],
                open_name=buy["open_name"],
                open=buy["opening"],
                at_floor=buy["opening"] == buy["down"],
                close_before=p.close[t0, j],
                below_one=streak,
                exit_signal=r.exit_signal,
                reason=r.reason,
                prior_possible=len(before),
                after_possible=len(after),
                blocked=end - signal - 1,
                delisted=r.exit,
                settlement=r.settlement,
                assumed_return=r.net,
                source=OFFICIAL[r.code],
            )
        )
    result = pd.DataFrame(loss)
    require(set(result.code) == set(OFFICIAL), "退市公司集合变化")
    table(FOLDER / "positions.csv", result)
    table(FOLDER / "days.csv", pd.DataFrame(sessions))
    dump(
        FOLDER / "audit.json",
        dict(
            books=len(b.book),
            checks=len(result),
            firms=result.code.nunique(),
            files={k: digest(FOLDER / k) for k in ("positions.csv", "days.csv")},
        ),
    )
    print(result.drop(columns=["source"]).to_string(index=False), flush=True)


def main():
    init()
    raw = oa.quotations()
    with gm.active(), ga.recent() as b:
        audit(b, raw)


if __name__ == "__main__":
    main()
