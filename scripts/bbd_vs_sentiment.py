# -*- coding: utf-8 -*-
"""修正 AUC 后重算 BBD vs 情绪分；并比较组合。"""
import pickle, json
from pathlib import Path
import numpy as np
from scipy.stats import spearmanr, pearsonr
ROOT = Path(r"E:/quant-dragon")
flow = {}
for f in sorted((ROOT/"data/alt").glob("flow_*.pkl")):
    try:
        blob = pickle.loads(f.read_bytes())
    except Exception:
        continue
    for d, row in blob.items():
        if d not in flow or len(row) > len(flow[d]):
            flow[d] = row
mkt = pickle.loads((ROOT/"data/backtest/cache/marketx_live.pkl").read_bytes())
days = sorted(set(mkt) & set(flow))
bbd, tot = {}, {}
for d in days:
    s = 0.0; a = 0.0
    for c, v in flow[d].items():
        q = (mkt.get(d) or {}).get(c) or {}
        amt = float(q.get("amount") or 0) * 1000.0
        if amt <= 0: continue
        s += (float(v.get("lg") or 0) + float(v.get("elg") or 0)) * amt
        a += amt
    bbd[d] = s / 1e8
    tot[d] = a / 1e8
ratio = {d: (bbd[d]/tot[d]*100 if tot[d] else np.nan) for d in days}
sent = pickle.loads((ROOT/"data/sentiment/series.pkl").read_bytes())
sse = pickle.loads((ROOT/"data/index/sse_daily.pkl").read_bytes())
idx_days = sorted(d for d in sse if d in mkt)
close = np.array([float(sse[d]["close"]) for d in idx_days])
ret1 = np.full(len(idx_days), np.nan); ret5 = np.full(len(idx_days), np.nan)
for i in range(1, len(idx_days)): ret1[i] = close[i]/close[i-1]-1
for i in range(5, len(idx_days)): ret5[i] = close[i]/close[i-5]-1

def auc(score, ret, horizon):
    s = np.asarray(score, float); r = np.asarray(ret, float)
    # 预测 d 的指标 → d+horizon 的收益：score[:-h], ret[h:]
    x = s[:-horizon]; y = r[horizon:]
    mask = np.isfinite(x) & np.isfinite(y)
    x, y = x[mask], y[mask]
    lab = y > 0
    if lab.sum()==0 or (~lab).sum()==0: return float("nan")
    rk = x.argsort().argsort().astype(float)
    n1 = lab.sum(); n0 = (~lab).sum()
    return float((rk[lab].sum() - n1*(n1-1)/2) / (n1*n0))

def ic(score, ret, horizon):
    s = np.asarray(score, float); r = np.asarray(ret, float)
    x = s[:-horizon]; y = r[horizon:]
    mask = np.isfinite(x) & np.isfinite(y)
    if mask.sum() < 30: return float("nan")
    return float(spearmanr(x[mask], y[mask]).statistic)

def q5(score, ret, horizon):
    s = np.asarray(score, float); r = np.asarray(ret, float)
    x = s[:-horizon]; y = r[horizon:]
    mask = np.isfinite(x) & np.isfinite(y)
    x, y = x[mask], y[mask]
    q = np.quantile(x, [0.2,0.4,0.6,0.8]); b = np.digitize(x, q)
    return [round(float(np.mean(y[b==k])*100),2) for k in range(5)]

out = []
series = [("情绪分", np.array([sent.get(d, np.nan) for d in idx_days])),
          ("BBD亿元", np.array([bbd.get(d, np.nan) for d in idx_days])),
          ("BBD占成交额%", np.array([ratio.get(d, np.nan) for d in idx_days]))]
for name, s in series:
    out.append({"name": name,
                "auc_next1": round(auc(s, ret1, 1),3), "auc_next5": round(auc(s, ret5, 5),3),
                "ic_next1": round(ic(s, ret1, 1),3), "ic_next5": round(ic(s, ret5, 5),3),
                "q5_ret5_pct": q5(s, ret5, 5),
                "spread_q5_q1_pp": round(q5(s, ret5, 5)[4]-q5(s, ret5, 5)[0],2)})
# 组合：zscore(sent)+zscore(bbd)
s_s = (series[0][1]-np.nanmean(series[0][1]))/np.nanstd(series[0][1])
s_b = (series[1][1]-np.nanmean(series[1][1]))/np.nanstd(series[1][1])
comb = s_s + s_b
out.append({"name": "情绪+BBD 等权z", "auc_next1": round(auc(comb, ret1, 1),3), "auc_next5": round(auc(comb, ret5, 5),3),
            "ic_next1": round(ic(comb, ret1, 1),3), "ic_next5": round(ic(comb, ret5, 5),3),
            "q5_ret5_pct": q5(comb, ret5, 5), "spread_q5_q1_pp": round(q5(comb, ret5, 5)[4]-q5(comb, ret5, 5)[0],2)})
s1 = series[0][1]; s2 = series[1][1]
mask = np.isfinite(s1)&np.isfinite(s2)
print(json.dumps(out, ensure_ascii=False, indent=1))
print("spearman(sent, bbd) = %.3f" % spearmanr(s1[mask], s2[mask]).statistic)
json.dump({"compare": out, "corr_sent_bbd": round(float(spearmanr(s1[mask], s2[mask]).statistic),3)},
          open(ROOT/"reports/bbd_vs_sentiment_20261206.json","w",encoding="utf-8"), ensure_ascii=False, indent=1)
