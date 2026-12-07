"""Stream complete B-entry × ordinary-exit × close-risk Cartesian research.

python -m research.rebuild.extended_exit_paths
python -m research.rebuild.extended_factorial_scan [--threads 12]
Re-run to continue the last completed batch. Use --lookup BUY REGULAR RISK_INDEX
to reconstruct a particular account, even when no global score table was stored.
"""
import argparse
import csv
import json
import math
import time

import numpy as np
from numba import njit, prange, get_thread_id, set_num_threads

from config.fees import report_roundtrip_pct
from research.rebuild import extended_exit_paths as paths
from research.rebuild import factorial_results as summary
from research.rebuild import factorial_scan as scan
from research.rebuild import v7_ma_exit as ma

OUT = paths.OUT
COUNTS = ("total", "min_n", "double", "double_min_n", "time_eligible")


class Study:
    def __init__(self):
        self.design = ma.f.read(OUT/"design.json")
        if (ma.digest(OUT/"paths.npz") != self.design["paths_sha256"]
                or ma.digest(scan.entry.OUT/"manifest.json") != self.design["entries"]):
            raise ValueError("Extended study inputs changed")
        bundle = np.load(OUT/"paths.npz")
        self.risk, self.ordinary = bundle["risk_days"], bundle["regular_days"]
        self.prices, self.entry = bundle["prices"], bundle["entry_px"]
        self.marks, self.entry_days = bundle["marks"], bundle["entry_days"]
        self.reps, self.classes = bundle["reps"], bundle["classes"]
        self.multiplicity = np.bincount(self.classes.ravel(), minlength=len(self.reps))
        self.cuts = np.array(self.design["cuts"])
        fee = report_roundtrip_pct(ma.f.read(ma.BASE))/100
        self.prices = np.log(self.prices/self.entry[:,None]*(1-fee))
        self.marks = np.log(self.marks/self.entry[None,:]*np.sqrt(1-fee))
        ids, matrix, self.aliases = scan.entry.load_entries()
        keys = list(map(tuple,bundle["keys"]))
        self.ix = np.array([ids.get(k,0) for k in keys], dtype=np.int32)
        if not np.all(self.ix):
            raise ValueError("Order dictionary must cover all independent lots")
        self.rows = np.arange(len(keys))
        self.width = len(ids)+1
        valid = np.zeros(self.width, bool)
        valid[self.ix] = True
        self.next = scan.next_orders(matrix, valid)
        self.max_count = int(np.sum(matrix!=0,axis=1).max())
        if self.max_count >= 1024:
            raise ValueError("Packed counters require fewer than 1024 first-choice order dates")
        self.buymult = np.array(list(map(len,self.aliases)),dtype=np.int64)
        self.control = next(i for i,names in enumerate(self.aliases) if scan.entry.CONTROL in names)
        self.bs = self.design["ordinary"].index(scan.exits.BASELINE)
        self.base = np.load(scan.OUT/"core/scores.npy",mmap_mode="r")[self.bs,self.control].copy()
        d = self.base
        self.base_numbers = np.array([d["log_nav"][0],d["log_nav"][1]-d["log_nav"][0],d["log_nav"][2],
                                      *(d["wins"]/d["n"])[:2],d["wins"].sum()/d["n"].sum(),
                                      *((2*d["n"]+2)//3)[:2],math.ceil(2*int(d["n"].sum())/3),
                                      244/(self.cuts[0]+1),244/(self.cuts[1]-self.cuts[0])])

    def block(self, indices):
        shape = len(indices), self.width
        depart = np.zeros(shape,np.int16)
        logs = np.zeros((*shape,3))
        packed = np.zeros(shape,np.uint64)
        for j,ix in enumerate(indices):
            risk, ordinary = self.reps[ix]
            day = np.minimum(self.risk[risk],self.ordinary[ordinary])
            depart[j,self.ix] = day
            value = self.prices[self.rows,day]
            for p,cut in enumerate(self.cuts):
                closed = (day<=cut) & ((day>self.cuts[p-1]) if p else True)
                packed[j,self.ix] |= closed.astype(np.uint64) << (p*10)
                packed[j,self.ix] |= ((value>0) & closed).astype(np.uint64) << (30+p*10)
                logs[j,self.ix,p] = np.where(day<=cut,value,np.where(self.entry_days<=cut,self.marks[p],0))
        return depart, logs, packed

    def item(self, coord):
        s,b = divmod(int(coord),len(self.aliases))
        ri,oi = self.reps[s]
        dep,logs,pack = self.block([s])
        lot = self.next[b,0]
        values = np.zeros(3)
        counts = 0
        while lot:
            values += logs[0,lot]
            counts += int(pack[0,lot])
            lot = self.next[b,dep[0,lot]]
        row = np.zeros(1,scan.SCORE)[0]
        row["log_nav"] = values
        row["n"] = [(counts>>(p*10))&1023 for p in range(3)]
        row["wins"] = [(counts>>(30+p*10))&1023 for p in range(3)]
        return dict(buy=self.aliases[b][0], sell=self.design["ordinary"][oi],
                    risk_index=int(ri), risk=dict(zip(self.design["levels"],self.design["risks"][ri])),
                    **summary.periods(row))


@njit(cache=True)
def lead(t,k,x,y,coord,leaders,criteria):
    a,b=criteria[t,k]
    if x>a+1e-12 or (abs(x-a)<=1e-12 and (y>b+1e-12 or (abs(y-b)<=1e-12 and coord<leaders[t,k]))):
        criteria[t,k,0],criteria[t,k,1],leaders[t,k]=x,y,coord


@njit(cache=True, parallel=True)
def stream(order,dep,logs,packed,start,sm,bm,base,counts,leaders,criteria,front,fid):
    width=len(bm)
    for buy in prange(width):
        t=get_thread_id()
        for s in range(len(dep)):
            lot=order[buy,0]
            train,val,full=0.,0.,0.
            code=np.uint64(0)
            while lot:
                train+=logs[s,lot,0]
                val+=logs[s,lot,1]
                full+=logs[s,lot,2]
                code+=packed[s,lot]
                lot=order[buy,dep[s,lot]]
            n0=int(code&1023)
            n1=int((code>>10)&1023)
            n=n0+n1+int((code>>20)&1023)
            w0=int((code>>30)&1023)
            w1=int((code>>40)&1023)
            w=w0+w1+int((code>>50)&1023)
            wr=w/n if n else -1.
            multi=bm[buy]*sm[s]
            coord=(start+s)*width+buy
            counts[t,0]+=multi
            lead(t,0,full,wr,coord,leaders,criteria)
            if n:
                lead(t,1,wr,full,coord,leaders,criteria)
            double=full>base[2]+1e-12 and wr>base[5]+1e-12
            if double:
                counts[t,2]+=multi
            if n>=base[8]:
                counts[t,1]+=multi
                lead(t,2,full,wr,coord,leaders,criteria)
                lead(t,3,wr,full,coord,leaders,criteria)
                if double:
                    lead(t,4,full,wr,coord,leaders,criteria)
                    counts[t,3]+=multi
                v=front[t,n,w]
                if full>v+1e-12 or (abs(full-v)<=1e-12 and coord<fid[t,n,w]):
                    front[t,n,w],fid[t,n,w]=full,coord
            if n0>=base[6] and n1>=base[7]:
                a,b=train-base[0],val-train-base[1]
                c,d=w0/n0-base[3],w1/n1-base[4]
                if min(a,b,c,d)>=-1e-12:
                    counts[t,4]+=multi
                    lead(t,5,min(a*base[9],b*base[10]),min(c,d),coord,leaders,criteria)


def run(args, study=None, folder=None, stream_fn=stream):
    set_num_threads(args.threads)
    if study is None:
        study=Study()
    if folder is None:
        folder=OUT
    if args.lookup:
        buy,sell,risk=args.lookup
        ri=int(risk)
        if not 0<=ri<len(study.design["risks"]):
            raise ValueError(f"Unknown risk configuration {risk}")
        s=study.classes[ri,study.design["ordinary"].index(sell)]
        b=next(i for i,v in enumerate(study.aliases) if buy in v)
        item=study.item(int(s)*len(study.aliases)+b)
        item["requested"]=dict(buy=buy,sell=sell,risk_index=ri,
                               risk=dict(zip(study.design["levels"],study.design["risks"][ri])))
        print(json.dumps(item,ensure_ascii=False,indent=2))
        return
    filename=folder/"checkpoint.npz"
    sentinel=np.iinfo(np.int64).max
    shape=(args.threads,study.max_count+1,study.max_count+1)
    front=np.full(shape,-np.inf)
    fids=np.full(shape,sentinel,dtype=np.int64)
    counts=np.zeros((args.threads,5),np.int64)
    leaders=np.full((args.threads,6),sentinel,dtype=np.int64)
    criteria=np.full((args.threads,6,2),-np.inf)
    state=dict(front=front,fids=fids,counts=counts,leaders=leaders,criteria=criteria)
    offset=getattr(args,"offset",0)
    if not 0<=offset<len(study.reps):
        raise ValueError("Invalid starting class")
    start=offset
    if filename.exists():
        with np.load(filename) as f:
            start=int(f["done"])
            if str(f["paths"])!=study.design["paths_sha256"]:
                raise ValueError("Checkpoint is for a different grid")
            saved_counts=f["counts"]
            saved_offset=int(f["offset"]) if "offset" in f else 0
            if saved_offset!=offset:
                raise ValueError("Checkpoint has a different initial class")
            expected=int(study.multiplicity[offset:start].sum())*int(study.buymult.sum())
            if not offset<=start<=len(study.reps) or int(saved_counts[:,0].sum())!=expected:
                raise ValueError("Checkpoint totals do not cover the stated completed prefix")
            if len(saved_counts)==args.threads:
                for k,arr in state.items():
                    arr[:]=f[k]
            else:
                counts[0]=saved_counts.sum(axis=0)
                old_front,old_ids=f["front"],f["fids"]
                front[0]=old_front.max(axis=0)
                fids[0]=np.where(old_front>=front[0]-1e-12,old_ids,sentinel).min(axis=0)
                old_criteria,old_leaders=f["criteria"],f["leaders"]
                for k in range(len(summary.ROLES)):
                    best=min(range(len(saved_counts)),
                             key=lambda t:(-old_criteria[t,k,0],-old_criteria[t,k,1],old_leaders[t,k]))
                    criteria[0,k],leaders[0,k]=old_criteria[best,k],old_leaders[best,k]
    finish=min(start+args.limit,len(study.reps)) if args.limit else len(study.reps)
    begin=time.perf_counter()
    for k in range(start,finish,args.batch):
        end=min(k+args.batch,finish)
        dep,logs,packed=study.block(range(k,end))
        stream_fn(study.next,dep,logs,packed,k,study.multiplicity[k:end],study.buymult,study.base_numbers,
                  counts,leaders,criteria,front,fids)
        if (k-start)//args.batch%10==9 or end==finish or k==start:
            tmp=filename.with_name("checkpoint.tmp.npz")
            np.savez_compressed(tmp,done=end,offset=offset,paths=study.design["paths_sha256"],**state)
            tmp.replace(filename)
            elapsed=time.perf_counter()-begin
            print(f"{end}/{len(study.reps)}; {elapsed:.1f}s; {(end-start)/elapsed:.2f} paths/s",flush=True)
    if offset or finish < len(study.reps):
        return
    all_counts=counts.sum(axis=0)
    expected=len(study.classes.ravel())*sum(map(len,study.aliases))
    if all_counts[0]!=expected:
        raise ValueError(f"Incomplete profile coverage {all_counts[0]} / {expected}")
    selected={}
    for k,name in enumerate(summary.ROLES):
        candidates=sorted(range(args.threads),key=lambda t:(-criteria[t,k,0],-criteria[t,k,1],leaders[t,k]))
        coord=leaders[candidates[0],k]
        if coord!=sentinel:
            selected[name]=study.item(coord)
    top=front.max(axis=0)
    ensemble=np.where(front>=top-1e-12,fids,sentinel).min(axis=0)
    points=sorted(((top[n,w],w/n,int(ensemble[n,w]),n,w)
                   for n,w in zip(*np.nonzero(np.isfinite(top)))),reverse=True)
    high=-1.
    pareto=[]
    for net,rate,coord,n,w in points:
        if rate>high+1e-12:
            item=study.item(coord)
            pareto.append(dict(buy=item["buy"],sell=item["sell"],risk_index=item["risk_index"],
                               n=n,wins=w,win=100*rate,net_pct=100*math.expm1(net)))
            high=rate
    with (folder/"pareto.csv").open("w",newline="",encoding="utf-8-sig") as f:
        writer=csv.DictWriter(f,fieldnames=list(pareto[0]))
        writer.writeheader()
        writer.writerows(pareto)
    ma.f.save(folder/"summary.json",dict(counts=dict(zip(COUNTS,map(int,all_counts))),selected=selected,
              unique_pairs=len(study.aliases)*len(study.reps),pareto_points=len(pareto),
              baseline=summary.periods(study.base)))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--threads",type=int,default=12)
    parser.add_argument("--batch",type=int,default=24)
    parser.add_argument("--limit",type=int)
    parser.add_argument("--lookup",nargs=3,metavar=("BUY","REGULAR","RISK_INDEX"))
    run(parser.parse_args())
