"""同群策略的纯数值内核。输入仅含调用方截断的价格与已知成员，不读文件或账户。"""

import numpy as np
from numba import njit, prange

K = 12


@njit(cache=True, parallel=True)
def nearest(r, count, sx, sx2, cross, mid, common, sums, sq):
    """40 日精确配对 Pearson。保留共同有效至少 32 天、近 20 日同向的前 K。"""
    n = len(r)
    best = np.full((n, K), -1, np.int16)
    corr = np.zeros((n, K), np.float32)
    for i in prange(n):
        mi = mid[i]
        for j in range(n):
            if i == j:
                continue
            mj = mid[j]
            m = count[i] if mj < 0 else count[j] if mi < 0 else common[mi, mj]
            if m < 32:
                continue
            x = sx[i] if mj < 0 else sums[i, mj]
            y = sx[j] if mi < 0 else sums[j, mi]
            xx = sx2[i] if mj < 0 else sq[i, mj]
            yy = sx2[j] if mi < 0 else sq[j, mi]
            cov = m * cross[i, j] - x * y
            vx = m * xx - x * x
            vy = m * yy - y * y
            lim = max(0.299999, corr[i, -1] - 0.000001)
            if (
                vx <= 1.0e-10
                or vy <= 1.0e-10
                or cov <= 0
                or cov * cov < lim * lim * vx * vy
            ):
                continue
            rho = np.float32(min(1.0, round(cov / np.sqrt(vx * vy), 6)))
            if rho < np.float32(0.30) or rho <= corr[i, -1]:
                continue
            a, b, c, k = 0.0, 0.0, 0.0, 0
            for d in range(20, 40):
                u, v = r[i, d], r[j, d]
                if np.isfinite(u) and np.isfinite(v):
                    a += u
                    b += v
                    c += u * v
                    k += 1
            if k < 16 or k * c <= a * b:
                continue
            rank = K - 1
            while rank > 0 and rho > corr[i, rank - 1]:
                corr[i, rank] = corr[i, rank - 1]
                best[i, rank] = best[i, rank - 1]
                rank -= 1
            corr[i, rank] = rho
            best[i, rank] = j
    return best, corr


@njit(cache=True)
def mutual(ix, best, rho, n):
    peer = np.full((n, K), -1, np.int16)
    weight = np.zeros((n, K), np.float32)
    for i in range(len(ix)):
        k = 0
        for h in range(K):
            j = best[i, h]
            if j < 0:
                break
            if i in best[j]:
                peer[ix[i], k] = ix[j]
                weight[ix[i], k] = rho[i, h]
                k += 1
    return peer, weight


def graph(hist):
    # 用实际交集计算矩，缺失收益不视为零。仅对有缺口的列补做矩阵乘法。
    assert len(hist) == 40
    valid = np.isfinite(hist)
    ix = np.flatnonzero(
        valid[-1] & (valid.sum(axis=0) >= 32) & (valid[-20:].sum(axis=0) >= 16)
    )
    r = np.ascontiguousarray(hist[:, ix].T, dtype=np.float64)
    mask = np.isfinite(r).astype(np.float64)
    count = mask.sum(axis=1)
    miss = count < 40
    sub = mask[miss]
    idx = np.full(len(ix), -1, dtype=np.int32)
    idx[miss] = np.arange(miss.sum())
    x = np.where(mask, r, 0.0)
    xx = x * x
    best, rho = nearest(
        r,
        count,
        x.sum(axis=1),
        xx.sum(axis=1),
        x @ x.T,
        idx,
        sub @ sub.T,
        x @ sub.T,
        xx @ sub.T,
    )
    return mutual(ix, best, rho, hist.shape[1])


@njit(cache=True, parallel=True)
def local_groups(peers, weights):
    """中心股的互选近邻子图。取相连且平均相关性最高的一簇，孤边退为弱关系。"""
    n, m, k = peers.shape
    members = np.full_like(peers, -1)
    info = np.zeros((n, m, 4), np.float32)
    for t in prange(n):
        for j in range(m):
            row = peers[t, j]
            if row[0] < 0:
                continue
            color = np.arange(k)
            # 边按强到弱排列。只用 >=0.35 的三角形构建紧密子群。
            for u in range(k):
                x = row[u]
                if x < 0 or weights[t, j, u] < np.float32(0.35):
                    break
                for v in range(u):
                    y = row[v]
                    if color[v] == color[u]:
                        continue
                    for h in range(k):
                        if peers[t, x, h] < 0 or weights[t, x, h] < np.float32(0.35):
                            break
                        if peers[t, x, h] == y:
                            a, b = color[u], color[v]
                            for slot in range(u + 1):
                                if color[slot] == a:
                                    color[slot] = b
                            break
            peak, chosen, size = 0.0, -1, 0
            for u in range(k):
                if row[u] < 0:
                    break
                if color[u] != u:
                    continue
                s, q = 0.0, 0
                for v in range(k):
                    if color[v] == u:
                        q += 1
                        s += weights[t, j, v]
                if q >= 2 and (s / q > peak or (s / q == peak and q > size)):
                    peak, chosen, size = s / q, u, q
            s, q = 0.0, 0
            for h in range(k):
                if row[h] < 0:
                    break
                if chosen < 0 or color[h] == chosen:
                    members[t, j, q] = row[h]
                    s += weights[t, j, h]
                    q += 1
            info[t, j, 0] = q
            info[t, j, 1] = s / q
            info[t, j, 3] = 1.0 if chosen >= 0 else 0.0
    for t in prange(5, n):
        for j in range(m):
            inter = 0
            if info[t, j, 0] > 0:
                for x in members[t, j]:
                    if x < 0:
                        break
                    inter += int(x in members[t - 5, j])
                info[t, j, 2] = inter / (info[t, j, 0] + info[t - 5, j, 0] - inter)
    return members, info


@njit(cache=True, parallel=True)
def peer_features(feat, members, valid):
    """使用信号前已冻结的成员。剔除本人，单位为百分点，广度和相关为小数。"""
    for t in prange(len(members)):
        for j in range(members.shape[1]):
            vals = np.zeros(5)
            counts = np.zeros(5)
            up, sq = 0, 0.0
            for other in members[t, j]:
                if other < 0:
                    break
                if not valid[t, other]:
                    continue
                for h in range(5):
                    r = feat[t, other, h]
                    if np.isfinite(r):
                        vals[h] += r
                        counts[h] += 1
                r1 = feat[t, other, 0]
                up += int(r1 > 0)
                sq += r1 * r1
            if counts[0] >= 2:
                for h in range(5):
                    if counts[h] >= 2:
                        feat[t, j, 28 + h] = vals[h] / counts[h]
                feat[t, j, 33] = up / counts[0]
                feat[t, j, 34] = feat[t, j, 0] - feat[t, j, 28]
                feat[t, j, 35] = np.sqrt(max(0.0, sq / counts[0] - feat[t, j, 28] ** 2))
