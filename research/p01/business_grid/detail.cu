// A warp selects the earliest coordinate among equal-scoring original
// parameters. Restore each nominal alias before tallying any frequency.
__device__ __forceinline__ void choose_one(double &v, int &p) {
    for(int stride=16;stride;stride>>=1) {
        double alt=__shfl_down_sync(0xffffffff,v,stride);
        int j=__shfl_down_sync(0xffffffff,p,stride);
        if(alt>v || (alt==v && j<p)) { v=alt;p=j; }
    }
}
__device__ __forceinline__ int sum_all(int n){
    for(int s=16;s;s>>=1)n+=__shfl_down_sync(0xffffffff,n,s);
    return n;
}

extern "C" __global__ void by_exit(
    const double * __restrict__ cell, const int * __restrict__ offsets,
    const int * __restrict__ exits, const int * __restrict__ flat,
    double * __restrict__ best, int * __restrict__ who,
    int * __restrict__ counts, int rows, int m, int first, int kinds) {
    int i=(blockIdx.x*blockDim.x+threadIdx.x)>>5;
    int lane=threadIdx.x&31;
    if(i>=rows*kinds)return;
    int b=i/kinds;
    int group=i%kinds;
    int a=offsets[group],last=offsets[group+1];
    int dest=((first+b)*kinds+group);
    double score[5]={-1.,-1.,-1.e9,-1.,-1.};
    int pos[5]={-1,-1,-1,-1,-1};
    int up=0,pass=0,trained=0;
    for(int u=a+lane;u<last;u+=32){
        int s=exits[u],raw=flat[u];
        #pragma unroll
        for(int k=0;k<5;k++){
            double v=cell[(b*5+k)*m+s];
            if(k==0 && v>13.55989340342811+1.e-10) up++;
            if(k==1 && v>0.) trained++;
            if(k==4 && v>0.) pass++;
            if(v>score[k]){score[k]=v;pos[k]=raw;}
        }
    }
    #pragma unroll
    for(int k=0;k<5;k++){
        choose_one(score[k],pos[k]);
        if(!lane){ best[dest*5+k]=score[k];who[dest*5+k]=pos[k]; }
    }
    pass=sum_all(pass);trained=sum_all(trained);up=sum_all(up);
    if(!lane){
        counts[dest*3]=pass;counts[dest*3+1]=trained;counts[dest*3+2]=up;
    }
}

extern "C" __global__ void by_entry(
    const double * __restrict__ best, const int * __restrict__ who,
    const int * __restrict__ counts, const int * __restrict__ entries,
    const int * __restrict__ inverse,
    double * __restrict__ maxima,int * __restrict__ buy,int * __restrict__ sell,
    int * __restrict__ totals,int groups,int kinds) {
    int i=(blockIdx.x*blockDim.x+threadIdx.x)>>5;
    int lane=threadIdx.x&31;
    if(i>=groups*kinds)return;
    int z=i/kinds,s=i%kinds;
    double score[5]={-1.,-1.,-1.e9,-1.,-1.};
    int pos[5]={-1,-1,-1,-1,-1};
    int count[3]={0,0,0};
    for(int b=entries[z]+lane;b<entries[z+1];b+=32){
        int r=inverse[b]*kinds+s;
        #pragma unroll
        for(int k=0;k<5;k++){
            double v=best[r*5+k];
            if(v>score[k]){score[k]=v;pos[k]=b;}
        }
        #pragma unroll
        for(int j=0;j<3;j++)count[j]+=counts[r*3+j];
    }
    #pragma unroll
    for(int k=0;k<5;k++){
        choose_one(score[k],pos[k]);
        if(!lane){
            maxima[i*5+k]=score[k];
            buy[i*5+k]=pos[k];
            sell[i*5+k]=pos[k]<0?-1:who[(inverse[pos[k]]*kinds+s)*5+k];
        }
    }
    #pragma unroll
    for(int k=0;k<3;k++){
        int v=sum_all(count[k]);
        if(!lane)totals[i*3+k]=v;
    }
}
