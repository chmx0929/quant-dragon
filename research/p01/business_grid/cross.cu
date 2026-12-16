// One thread follows one feasible single-position account. Data are indexed by
// executable fill id and exit profile, not by stock return or ex post rank.
extern "C" __global__ void replay(
    const short * __restrict__ next, const int * __restrict__ outcomes,
    const double * __restrict__ record, const int * __restrict__ last,
    const int * __restrict__ weight, double * __restrict__ results,
#ifdef BY_STRATEGY
    double * __restrict__ cell,
#endif
    int n, int m, int nday, int trainEnd, int midEnd){
    int b=blockIdx.x;
    int lane=threadIdx.x;
    if (b>=n) return;
    const short *path=next+(long long)b*nday;
    // All threads in the block share the same close-of-day entry policy.
    __shared__ int jump[1536];
    for (int k=lane;k<nday;k+=blockDim.x) jump[k]=path[k];
    __syncthreads();
    double best[5]={-1.,-1.,-1.e9,-1.,-1.};
    int chosen[5]={-1,-1,-1,-1,-1};
    int good=0,qualified=0,up=0;
    for(int s=lane;s<m;s+=blockDim.x){
        double nav=1.,peak=1.,early=-1.,mid=-1.;
        bool safe=true;
        int nc=0,nw=0,nt=0,n25=0;
        int eid=jump[0];
        while(eid>=0){
            int r=outcomes[eid*m+s];
            int end=last[r];
            const double *row=record+(long long)r*6;
            if(end>trainEnd && early<0.)early=nav*row[4];
            if(end>midEnd && mid<0.)mid=nav*row[5];
            safe &= (row[3]<=0.21615473511444838+1.e-12 &&
                     nav*row[1]>=peak*(1.-0.21615473511444838-1.e-12));
            peak=fmax(peak,nav*row[2]);
            if(end<nday-1){
                nc+=1;
                nw+=int(row[0]>1.+1.e-12);
                nt+=int(end<=trainEnd);
                n25+=int(end>trainEnd && end<=midEnd);
            }
            nav*=row[0];
            eid=jump[end];
        }
        if (early<0.)early=nav;
        if (mid<0.)mid=nav;
        bool risk=nc>=80 && safe;
        bool better=nav>13.55989340342811+1.e-10;
        bool beats=better && risk && nw*16>=9*nc;
        up+=better?weight[s]:0;
        good+=beats?weight[s]:0;
        qualified+=nt>=40?weight[s]:0;
        // min(train^(1/3), 2025) is monotone in the stated log objective.
        double v[5]={nav,nt>=40?early:-1.,
            nt>=40 && n25>=10?fmin(cbrt(early),mid/early):-1.e9,
            risk?nav:-1.,beats?nav:-1.};
        #pragma unroll
        for(int j=0;j<5;j++){
#ifdef BY_STRATEGY
            cell[((long long)b*5+j)*m+s]=v[j];
#endif
            if(v[j]>best[j]){
                best[j]=v[j];chosen[j]=s;
            }
        }
    }
    // Per-warp reductions. Equal results use the earliest parameter row.
    __shared__ double scores[5][32];
    __shared__ int picks[5][32], counts[3][32];
    int warp=lane>>5;
    int offset=lane&31;
    #pragma unroll
    for(int j=0;j<5;j++){
        double cur=best[j];int pick=chosen[j];
        for(int i=16;i>0;i>>=1){
            double other=__shfl_down_sync(0xffffffff,cur,i);
            int id=__shfl_down_sync(0xffffffff,pick,i);
            if(other>cur || (other==cur && id<pick)){cur=other;pick=id;}
        }
        if(!offset){scores[j][warp]=cur;picks[j][warp]=pick;}
    }
    for(int i=16;i>0;i>>=1){
        good+=__shfl_down_sync(0xffffffff,good,i);
        qualified+=__shfl_down_sync(0xffffffff,qualified,i);
        up+=__shfl_down_sync(0xffffffff,up,i);
    }
    if(!offset){counts[0][warp]=good;counts[1][warp]=qualified;counts[2][warp]=up;}
    __syncthreads();
    if(lane<5){
        int j=lane;
        double cur=scores[j][0];int pick=picks[j][0];
        for(int i=1;i<(blockDim.x>>5);i++){
            double other=scores[j][i];int id=picks[j][i];
            if(other>cur || (other==cur && id<pick)){cur=other;pick=id;}
        }
        results[b*13+2*j]=cur;
        results[b*13+2*j+1]=pick;
    }
    if(lane<3){
        int total=0;
        for(int i=0;i<(blockDim.x>>5);i++)total+=counts[lane][i];
        results[b*13+10+lane]=total;
    }
}
