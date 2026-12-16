// Single-position, close-to-next-open account.  One block per buy recipe,
// market filter and gap cap.  Every sale is evaluated before the reduction.
using I = int;
using F = double;
constexpr int W=32, NW=16, THREADS=W*NW, Q=14, COUNTS=7;
constexpr unsigned ALL=0xffffffff;
__device__ __forceinline__ F hi(F a,F b){ return a>b?a:b; }
__device__ __forceinline__ F lo(F a,F b){ return a<b?a:b; }
__device__ __forceinline__ void best3(F &a,F &b,F &c,F x){
    if(x>a){ c=b; b=a; a=x; }
    else if(x>b){ c=b; b=x; }
    else if(x>c) c=x;
}
__device__ __forceinline__ void prefer(F &val,I &id,F other,I k) {
    if(other>val || (other==val && k<id)){ val=other; id=k; }
}
__device__ __forceinline__ void warpbest(F &val,I &id) {
    #pragma unroll
    for(I s=16;s>0;s>>=1){
        F other=__shfl_down_sync(ALL,val,s);
        I k=__shfl_down_sync(ALL,id,s);
        prefer(val,id,other,k);
    }
}
__device__ __forceinline__ I total(I val){
    #pragma unroll
    for(I s=16;s>0;s>>=1) val+=__shfl_down_sync(ALL,val,s);
    return val;
}
extern "C" __global__ void explore(
    const I *__restrict__ series, const unsigned char *__restrict__ levels,
    const unsigned char *__restrict__ gate, const I *__restrict__ ids,
    const I *__restrict__ sale, const double4 *__restrict__ path,
    const double4 *__restrict__ marks, const I *__restrict__ cuts,
    const I *__restrict__ when, const I *__restrict__ lookup, const double4 *__restrict__ suffix,
    const F *__restrict__ ref, I first, I length, I markets, I caps, I sales,
    F *__restrict__ values, I *__restrict__ selected, I *__restrict__ stats
){
    const I r=blockIdx.x;
    const I entry=r/(markets*caps), m=r/caps%markets, cap=r%caps;
    const I tid=threadIdx.x, lane=tid%32, warp=tid/32;
    const I *row=series+entry*length;
    __shared__ I next[1537], after[49];
    __shared__ unsigned bits[48];
    __shared__ F val[Q][NW];
    __shared__ I loc[Q][NW], cnt[COUNTS][NW];
    I words=(length+31)/32;
    for(I i=warp;i<words;i+=NW){
        I d=i*32+lane, e=(d<length ? row[d] : -1);
        bool ok=(e>=0 && levels[e]<=cap && gate[m*length+d]);
        unsigned z=__ballot_sync(ALL,ok);
        if(lane==0)bits[i]=z;
    }
    __syncthreads();
    if(tid==0){
        I later=-1;
        next[length]=-1;
        for(I k=words-1;k>=0;k--){
            after[k]=later;
            if(bits[k]) later=row[k*32+__ffs(bits[k])-1];
        }
    }
    __syncthreads();
    for(I d=tid;d<length;d+=THREADS){
        I k=d/32;
        unsigned z=bits[k]>>(d%32);
        next[d]=z ? row[d+__ffs(z)-1] : after[k];
    }
    __syncthreads();

    F score[Q];
    #pragma unroll
    for(I k=0;k<Q;k++)score[k]=-1;
    I n=0,w=0;
    F cash=1;
    if(tid<sales) {
        F peak=1,dd=0,year=1,minimum=1.e20;
        F A=1,B=1,C=1, a=1,b=1,c=1, recent=1, top=1, late=0;
        F annual=1,change=1;
        I fewest=100000, before=0,last=0;
        I e=next[0];
        #pragma unroll 1
        for(I y=0;y<5;y++) {
            const I until=y==4 ? length:cuts[y];
            while(e>=0){
                I key=ids[e*sales+tid];
                I d=sale[key];
                if(d>until)break;
                double4 trade=path[key];
                if(d>cuts[2]){
                    double4 tail=when[e]<cuts[2] ? suffix[lookup[key]]:trade;
                    late=hi(late,hi(tail.w,1-recent*tail.y/top));
                    top=hi(top,recent*tail.z);
                    recent*=tail.x;
                    if(d<length)best3(a,b,c,tail.x);
                }
                dd=hi(dd,hi(trade.w,1-cash*trade.y/peak));
                peak=hi(peak,cash*trade.z);
                cash*=trade.x;
                if(d<length){
                    n++; w+=(trade.x>1); best3(A,B,C,trade.x);
                }
                e=cash>0 ? next[d]:-1;
            }
            F end=cash,loss=dd;
            if(e>=0 && when[e]<until){
                double4 piece=marks[e];
                end*=piece.x;
                loss=hi(loss,hi(piece.w,1-cash*piece.y/peak));
            }
            change=year>0 ? end/year:0;
            if(y>=first){
                fewest=min(fewest,n-before);
                minimum=lo(minimum,change);
                if(n>=12*(1+y-first) && fewest>=4){
                    F f=end/(A*B*C)*minimum*minimum*(1-loss)*(1-loss)*(1-loss);
                    score[y]=f;
                    if(y==2 || y==3){
                        score[y+3]=end;
                        if(minimum>=.95 && change>=1.05)score[y+10]=f;
                        if(y==2 && loss<=.25)score[7]=end;
                    }
                }
            }
            if(y==2)last=n;
            if(y==3)annual=change;
            before=n;
            year=end;
        }
        score[8]=cash;
        if(n>=15*(5-first)){
            if(dd<=.20)score[9]=cash;
            if(cash>ref[0] && dd<=ref[1]+1.e-12 && F(w)/n>=ref[2]-1.e-12)score[10]=cash;
        }
        if(annual>ref[3] && change>ref[4] && late<=ref[5]+1.e-12 && n-last>=30 && recent/(a*b*c)>1)
            score[11]=recent;
    }
    I counts[COUNTS]={n>0,cash>ref[0] && tid<sales,score[9]>=0,score[10]>=0,score[11]>=0,cash==0,tid<sales};
    #pragma unroll
    for(I k=0;k<Q;k++) {
        F f=score[k]; I s=f<0 ? -1:tid;
        warpbest(f,s);
        if(lane==0){val[k][warp]=f;loc[k][warp]=s;}
    }
    #pragma unroll
    for(I k=0;k<COUNTS;k++){
        I v=total(counts[k]); if(lane==0)cnt[k][warp]=v;
    }
    __syncthreads();
    if(warp<Q){
        F f=lane<NW ? val[warp][lane]:-1;
        I s=lane<NW ? loc[warp][lane]:-1;
        warpbest(f,s);
        if(lane==0){values[r*Q+warp]=f; selected[r*Q+warp]=s;}
    }
    if(warp<COUNTS){
        I num=total(lane<NW ? cnt[warp][lane]:0);
        if(lane==0)stats[r*COUNTS+warp]=num;
    }
}
