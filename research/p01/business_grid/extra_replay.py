"""复算历史形态、旧卖点或主营补证的一个坐标。"""

import argparse
import numpy as np
import pandas as pd

from . import (
    audit,
    design,
    events,
    halt,
    historical_exits as ex,
    historical_search as history,
)
from . import (
    integrated,
    interior,
    replay,
    summarize,
    technical_forms as forms,
    technical_search as tech,
)
from . import technical_universe as universe
from .settings import OUT, check, require


def crosscheck(x, b, s, spec, folder):
    xx, buy = interior.direct_args(x, b)
    stocks = ex.stock(x.a)
    groups = ex.classification(*ex.chart(x.a.p, x.a.df)[int(x.mode != "online")])
    h, o = ex.trace(xx, buy, s, stocks, groups)
    # 不从之前的寻参结果读取回报。按同一买点重新出价，核对每个实际买入的退出交易日。
    slot = {(r.day, r.code): i for i, r in enumerate(x.df.itertuples())}
    lag = events.policy.DELAY[int(b[1])]
    actual = o[o.entry.notna()]
    if len(actual):
        ids = np.asarray(
            [slot[(r.signal, r.code)] * 3 + lag for r in actual.itertuples()], np.int32
        )
        dates = ex.exits(
            s[None, :],
            ids,
            x.signals,
            x.df.k.to_numpy(np.int32),
            stocks,
            groups,
            x.a.stop,
        )[0]
        expected = [x.a.p.pos[v] if pd.notna(v) else x.a.stop for v in actual.exit]
        require(np.array_equal(dates, expected), "旧卖点成交日不一致")
    replay.persist(folder, "parameters", pd.DataFrame([spec]))
    return h, o


def query(task, mode, bi, si, stock):
    folder = OUT / "lookup" / f"{task}_{mode}_{stock}_{bi}_{si}"
    if task == "technical":
        require(mode in tech.MODES, "形态只支持线上和财报主体")
        require(stock == 364, "形态独立编号，请使用默认个股条件")
        specs = list(forms.terms())
        b = forms.buys()
        s = np.asarray(list(design.sells()), np.int32)
        form, i = divmod(bi, len(b))
        require(0 <= form < len(specs) and 0 <= si < len(s), "形态坐标越界")
        a = universe.assets()
        x = universe.tape(a, mode)
        engine = forms.Forms(x)
        verified = tech.direct(engine, specs[form], b[i], s[si], folder)
        h, o = audit.trace(engine.adjusted(specs[form]), b[i], s[si])
        audit.verify_summary(verified, h, o)
    else:
        a = events.assets()
        events.with_book(a, "base")
        if task == "historical":
            require(stock == 364, "旧卖点使用独立编号，个股条件固定")
            b = pd.read_parquet(ex.ROOT / "buy.parquet").to_numpy()
            s = pd.read_csv(ex.ROOT / "sell.csv")
            require(0 <= bi < len(b) and 0 <= si < len(s), "旧卖点坐标越界")
            sell = s.iloc[si][list(ex.FIELDS)].to_numpy(np.int32)
            spec = (
                dict(zip(interior.BUY_FIELDS, b[bi], strict=True))
                | s.iloc[si].to_dict()
            )
            x = events.tape(a, mode, stock=False)
            h, o = crosscheck(x, b[bi], sell, spec, folder)
        else:
            require(mode == integrated.MODE, "补证查询需 joint_fused")
            b, s = design.grid("strategy")
            q = pd.DataFrame([dict(stock_id=stock, buy_id=bi, sell_id=si)])
            bb, ss = summarize.parameters(q, b, s)
            x = events.tape(a, mode, stock=True)
            h, o = audit.trace(x, bb[0], ss[0])
            replay.persist(folder, "parameters", summarize.describe(q, b, s))
    stats = dict(
        task=task,
        mode=mode,
        stock=stock,
        buy_id=bi,
        sell_id=si,
        **audit.summary(h, o),
        **halt.stopped(h, o),
    )
    replay.persist(folder, "account", pd.DataFrame([stats]))
    replay.persist(folder, "nav", h)
    replay.persist(
        folder, "trades", integrated.annotate(x, o) if mode == integrated.MODE else o
    )
    replay.persist(folder, "periods", audit.slices(h, o).reset_index())
    print(folder, stats, flush=True)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("task", choices=("technical", "historical", "integrated"))
    cli.add_argument("mode", choices=history.MODES)
    cli.add_argument("buy_id", type=int)
    cli.add_argument("sell_id", type=int)
    cli.add_argument("--stock", type=int, default=364)
    args = cli.parse_args()
    check()
    query(args.task, args.mode, args.buy_id, args.sell_id, args.stock)


if __name__ == "__main__":
    main()
