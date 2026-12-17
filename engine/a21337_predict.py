"""冻结模型的只读推理。生产进程不训练，不加载 pickle，不依赖研究目录。"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from io import BytesIO
import json
from pathlib import Path

from numba import njit
import numpy as np

from .a21337_factors import COLUMNS, MARKET


@njit(cache=True)
def trees(x, roots, features, thresholds, children, missing, binary, sign):
    """每棵数值树使用原生双精度阈值。缺失值沿训练时的方向处理。"""
    n = x.shape[0]
    y = np.empty(n, np.float32)
    for i in range(n):
        score = 0.0
        for root in roots:
            node = root
            while features[node] >= 0:
                v = x[i, features[node]]
                go_left = False
                if np.isnan(v):
                    if missing[node]:
                        go_left = missing[node] > 0
                    else:
                        go_left = 0.0 <= thresholds[node]
                else:
                    go_left = v <= thresholds[node]
                node = children[node, 0 if go_left else 1]
            score += thresholds[node]
        if binary:
            score = 1.0 / (1.0 + np.exp(-score))
        y[i] = score * sign
    return y


def forecast(bundle, name, x, market=None, additional=None):
    meta = bundle["metadata"]["models"][name]
    key = name + "__"
    raw = x
    if meta["extra"]:
        if additional is None or additional.shape != (len(x), meta["extra"]):
            raise ValueError("模型的扩展输入缺失")
        raw = np.column_stack((raw, additional))
    if meta["market"]:
        if market is None or market.shape != (len(MARKET),):
            raise ValueError("市场输入缺失")
        raw = np.column_stack((raw, np.broadcast_to(market, (len(x), len(market))).astype(np.float32)))
    if raw.ndim != 2 or raw.shape[1] != meta["size"] or np.isinf(raw).any():
        raise ValueError("因子数量异常或含无穷值")
    if meta["kind"] == "tree":
        return trees(
            np.ascontiguousarray(raw, np.float32),
            *(bundle[key + k] for k in ("roots", "split", "value", "next", "missing")),
            meta["binary"],
            meta["sign"],
        )
    if meta["kind"] != "mlp":
        raise ValueError("模型类型无效")
    z = (raw[:, bundle[key + "cols"]] - bundle[key + "median"]) / bundle[key + "scale"]
    h = np.arcsinh(z)
    h[~np.isfinite(h)] = 0.0
    h = np.clip(h, -5.0, 5.0)
    for i in range(3):
        h = h @ bundle[key + "w" + str(i)].T + bundle[key + "b" + str(i)]
        if i < 2:
            h = h / (1 + np.exp(-np.clip(h, -40.0, 40.0)))
    score = h.reshape(len(h), 5, 4)
    return np.column_stack(
        (score.mean(axis=1), score[:, 0, 0], score[:, 1, 0], score[:, 2, 0], score[:, 0, 1])
    )


@lru_cache(maxsize=3)
def unpack(raw, checksum):
    if hashlib.sha256(raw).hexdigest() != checksum:
        raise ValueError("模型文件摘要不符")
    with np.load(BytesIO(raw), allow_pickle=False) as src:
        out = {k: src[k] for k in src.files}
    info = json.loads(out.pop("description").item())
    if info["base"] != COLUMNS or info["market_fields"] != MARKET or info["format"] != 1:
        raise ValueError("字段顺序或模型格式与当前版本不一致")
    for v in out.values():
        v.flags.writeable = False
    return {**out, "metadata": info}


def load(path, checksum):
    return unpack(Path(path).read_bytes(), checksum)
