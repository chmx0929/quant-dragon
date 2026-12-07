"""Run a disjoint OpenCL tail, then merge exact CPU/GPU counts, leaders and Pareto cells.

The CPU prefix checkpoint must end at the tail's first class. Both files
record the same path table fingerprint, and weighted counts are checked again.
"""
import argparse
import os
import time

import numpy as np

from research.rebuild import extended_factorial_scan as cpu
from research.rebuild import factorial_scan as scan
from research.rebuild import v7_ma_exit as ma

OUT = cpu.OUT
TAIL = OUT / "gpu_tail"
PREFIX = OUT / "cpu_prefix.npz"


def capture_prefix(split):
    while not PREFIX.exists():
        source = OUT / "checkpoint.npz"
        with np.load(source) as checkpoint:
            done = int(checkpoint["done"])
        if done > split:
            raise ValueError(f"Prefix checkpoint {done} passed expected boundary {split}")
        if done == split:
            os.link(source,PREFIX)
            break
        time.sleep(1.)
    with np.load(PREFIX) as f:
        if int(f["done"]) != split:
            raise ValueError("Wrong captured boundary")
    print(f"Preserved CPU classes [0,{split})",flush=True)


def gpu_tail(args):
    from research.rebuild.factorial_opencl import Replay
    TAIL.mkdir(exist_ok=True)
    cpu.set_num_threads(args.threads)
    study=cpu.Study()
    device=Replay(study.next)
    try:
        selections=np.linspace(0,len(study.reps)-1,12,dtype=int)
        dep,logs,packed=study.block(selections)
        begin=time.perf_counter()
        values,counts=device.run(dep,logs,packed)
        duration=time.perf_counter()-begin
        phase=np.searchsorted(study.cuts,dep).astype(np.uint8)
        won=((packed>>30)!=0).astype(np.uint8)
        # 12 actual exit classes × ALL distinct buy schedules, including
        # expiry spanning years, stuck exits and the buy-and-hold control.
        ref=np.zeros((len(dep),len(study.next)),scan.SCORE)
        scan.replay_block(study.next,dep,logs,phase,won,ref)
        if not np.allclose(ref["log_nav"],values[:,1:,:],atol=1e-12,rtol=0):
            raise ValueError("CPU/GPU wealth discrepancy")
        for i in range(3):
            if (not np.array_equal(ref["n"][:,:,i],(counts[:,1:]>>(i*10))&1023)
                    or not np.array_equal(ref["wins"][:,:,i],(counts[:,1:]>>(30+i*10))&1023)):
                raise ValueError("CPU/GPU count discrepancy")
        ma.f.save(TAIL/"parity.json",dict(accounts=int(ref.size),paths=selections.tolist(),
                                         wall_s=duration,absolute_tolerance=1e-12))
        del values,counts,ref
        print(f"GPU parity {len(dep)*len(study.next):,} accounts. GPU-only {duration:.3f}s",flush=True)
        cpu.run(args,study,TAIL,stream_fn=device)
    finally:
        device.close()


def merge(args):
    cpu.set_num_threads(args.threads)
    study=cpu.Study()
    n=len(study.reps)
    sentinel=np.iinfo(np.int64).max
    size=study.max_count+1
    front=np.full((1,size,size),-np.inf)
    fids=np.full((1,size,size),sentinel,np.int64)
    counts=np.zeros((1,len(cpu.COUNTS)),np.int64)
    leaders=np.full((1,len(cpu.summary.ROLES)),sentinel,np.int64)
    criteria=np.full((1,len(cpu.summary.ROLES),2),-np.inf)
    manifest=[]
    for file,begin,end in ((PREFIX,0,args.offset),(TAIL/"checkpoint.npz",args.offset,n)):
        with np.load(file) as f:
            start=int(f["offset"]) if "offset" in f else 0
            if (int(f["done"])!=end or start!=begin or str(f["paths"])!=study.design["paths_sha256"]):
                raise ValueError(f"Wrong segment {file}")
            new_counts=f["counts"].sum(axis=0)
            expected=int(study.multiplicity[begin:end].sum())*int(study.buymult.sum())
            if int(new_counts[0])!=expected:
                raise ValueError("Segment population discrepancy")
            counts[0]+=new_counts
            fc,fi=f["front"],f["fids"]
            sc,si=f["criteria"],f["leaders"]
            for thread in range(len(fc)):
                improve=fc[thread]>front[0]+1e-12
                tie=(fc[thread]>=front[0]-1e-12)&(fi[thread]<fids[0])
                mask=improve|tie
                front[0,mask],fids[0,mask]=fc[thread,mask],fi[thread,mask]
                for k in range(sc.shape[1]):
                    a,b=sc[thread,k]
                    x,y=criteria[0,k]
                    if a>x+1e-12 or (a>=x-1e-12 and (b>y+1e-12 or (b>=y-1e-12 and si[thread,k]<leaders[0,k]))):
                        criteria[0,k],leaders[0,k]=sc[thread,k],si[thread,k]
            manifest.append(dict(start=begin,end_exclusive=end,weighted=expected,sha256=ma.digest(file)))
    tmp=OUT/"merged.tmp.npz"
    np.savez_compressed(tmp,offset=0,done=n,paths=study.design["paths_sha256"],
                        front=front,fids=fids,counts=counts,leaders=leaders,criteria=criteria)
    tmp.replace(OUT/"checkpoint.npz")
    ma.f.save(OUT/"segments.json",dict(segments=manifest,total_classes=n,paths_sha256=study.design["paths_sha256"]))
    args.offset=0
    cpu.run(args,study,OUT)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("capture-prefix","tail","merge"))
    parser.add_argument("--offset",type=int,required=True)
    parser.add_argument("--threads",type=int,default=6)
    parser.add_argument("--batch",type=int,default=48)
    parser.add_argument("--limit",type=int)
    parser.add_argument("--lookup",nargs=3)
    args=parser.parse_args()
    if args.action=="tail":
        gpu_tail(args)
    elif args.action=="capture-prefix":
        capture_prefix(args.offset)
    else:
        merge(args)
