"""每日 T-1 截止的去市场收益图。跨历史分段各自预热，主图完全不读指数成分。"""

import argparse
import time
import numpy as np
from numba import set_num_threads
from threadpoolctl import threadpool_limits

from .common import assets, folder, save

from engine.a21337_peer import K, graph as graph


def build(tag):
    start = time.perf_counter()
    a = assets(tag)
    p = a.p
    n, m = a.stop - a.begin, len(p.codes)
    assert m < 32767 and a.begin >= 65
    # 与 engine/v7_peer.py 中的市场残差同义，使用百分数利于数值稳定。
    excess = (p.ret - np.r_[np.nan, p.market[1:] / p.market[:-1] - 1][:, None]) * 100.0
    excess[~p.available] = np.nan
    edges = np.full((n, m, K), -1, np.int16)
    weights = np.zeros((n, m, K), np.float32)
    for i, t in enumerate(range(a.begin, a.stop)):
        edges[i], weights[i] = graph(excess[t - 40 : t])
        if i in (0, 24) or i % 150 == 149:
            print(
                tag,
                i + 1,
                n,
                "mutual>=2",
                int((edges[i, :, 1] >= 0).sum()),
                "seconds",
                round(time.perf_counter() - start, 1),
                flush=True,
            )
    assert not (edges == np.arange(m)[None, :, None]).any()
    save(
        tag,
        neighbors=edges,
        rho=weights,
        residual=excess[a.begin : a.stop].astype("f4"),
        graph_days=np.asarray(p.days[a.begin : a.stop]),
        graph_codes=np.asarray(p.codes),
    )
    print(
        tag,
        "graph ready",
        folder(tag),
        round(time.perf_counter() - start, 1),
        flush=True,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("tags", nargs="*", default=["recent", "past"])
    args = cli.parse_args()
    set_num_threads(10)
    with threadpool_limits(limits=7, user_api="blas"):
        for tag in args.tags:
            build(tag)
