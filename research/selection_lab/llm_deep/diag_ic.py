
import pickle, sys, time
from pathlib import Path
import numpy as np, pandas as pd
from scipy.stats import spearmanr
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import eval_lib as E
import llm_rules as LR
from lightgbm import LGBMRegressor

panel=pickle.loads((ROOT/"research/selection_lab/llm_deep/panel.pkl").read_bytes())
preds=pickle.loads((ROOT/"research/selection_lab/llm_deep/deep_preds.pkl").read_bytes())
ctx=E.Ctx(); dfa=ctx.enrich()
dfb=pd.DataFrame(panel["cand"]); dfb["day_idx"]=panel["cand_day"]; dfb["code_idx"]=panel["cand_code"]
for h in (1,2,3): dfb[f"ex{h}"]=panel["EX"][h][dfb.day_idx.values, dfb.code_idx.values]
CTX=panel["CTX"]
for j,nm in enumerate(panel["CTX_names"]): dfb["d_"+nm]=CTX[dfb.day_idx.values,j]
dfb["idx_pct"]=dfb["d_idx_pct"]; dfb["breadth"]=dfb["d_breadth"]; dfb["idx_ret5"]=dfb["d_idx_ret5"]; dfb["amt_ratio"]=dfb["d_amt_ratio"]
dfb["fold"]=None
for name,tr_end,ts,te in E.FOLDS: dfb.loc[(dfb.signal_date>=ts)&(dfb.signal_date<=te),"fold"]=name
# deep OOS IC
for name,d in preds.items():
    idx=np.asarray(d["idx"],int)
    sub=dfb.iloc[idx]
    out=[]
    for k,h in enumerate((1,2,3)):
        y=sub[f"ex{h}"].values; x=d["reg"][:,k]
        m=np.isfinite(y)
        ic=spearmanr(x[m],y[m]).correlation
        out.append(round(float(ic),4))
    print(f"[IC] deep fold {name}: rankIC h1,h2,h3 = {out}  n={len(idx)}")

# LGBM seed robustness on A (7494 rows)
p=dict(n_estimators=300,learning_rate=.025,num_leaves=15,min_child_samples=50,reg_lambda=10,
       subsample=.8,colsample_bytree=.8,n_jobs=4,verbosity=-1)
print("\n[LGBM 基线种子敏感性] A=7494行(label 口径同基线)")
res=[]
for seed in (7,8,9,10,11):
    df=dfa.copy(); df["sc"]=np.nan
    for name,tr_end,ts,te in E.FOLDS:
        trm=(df.signal_date<=tr_end)&df["ex1"].notna(); tem=(df.signal_date>=ts)&(df.signal_date<=te)
        m=LGBMRegressor(random_state=seed,**p).fit(df.loc[trm,E.V5].astype(float).values, df.loc[trm,"ex1"].astype(float).values)
        df.loc[tem,"sc"]=m.predict(df.loc[tem,E.V5].astype(float).values)
    mask=(df.sc>0)&(df.idx_pct>0.5)&(df.breadth>0.55)&df.sc.notna()
    sig=E.top1_signals(df,ctx,"sc",mask)
    folds=[]
    for name,tr_end,ts,te in E.FOLDS:
        sm={k:v for k,v in sig.items() if ts<=ctx.rows_days[k]<=te}
        r=E.run_signals(ctx,sm,1); folds.append((r["n"],r["ex_win"]))
    tot=E.run_signals(ctx,sig,1)
    res.append((seed,tot["n"],tot["ex_win"],tot["cum"],tot["mdd"],folds))
    print(f" seed={seed} n={tot['n']} ex_win={tot['ex_win']} cum={tot['cum']:.1f} mdd={tot['mdd']:.1f} folds={folds}")
ex=[r[2] for r in res]
print(f" A 基线 ex_win 均值={np.mean(ex):.1f} std={np.std(ex):.1f} min={min(ex)} max={max(ex)}")
