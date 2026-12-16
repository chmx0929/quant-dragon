// Compare two classified universes at identical nominal entry and exit coordinates.
// Only identical buy paths or sale calendars are shared. Counts include every alias.
struct Account {
    double nav,dd,tr,mid;
    unsigned short closed,wins,early,in25;
};

extern "C" __global__ void paired_account(
    const short * __restrict__ paths, const int * __restrict__ rows,
    const double * __restrict__ data, const int * __restrict__ end,
    const int * __restrict__ chosen,Account * __restrict__ output,
    int days,int early,int mid,int all_sells,int width,
    const double *__restrict__ earlier,double *__restrict__ yearly,
    int cut22,int cut23,int first){
    int b=blockIdx.x;
    int lane=threadIdx.x;
    __shared__ int lookup[1536];
    __shared__ double best[4][8];
    __shared__ int picked[4][8];
    double top[4]={-1.,-1.,-1.,-1.};
    int winner[4]={-1,-1,-1,-1};
    for(int t=lane;t<days;t+=blockDim.x) lookup[t]=paths[(long long)b*days+t];
    __syncthreads();
    for(int j=lane;j<width;j+=blockDim.x){
        int sell=chosen[j];
        double nav=1.,peak=1.,dd=0.,tr=-1.,screen=-1.;
        double p22=-1.,p23=-1.;
        int nc=0,nw=0,ne=0,n25=0,n22=0,n23=0;
        int i=lookup[0];
        while(i>=0){
            int q=rows[i*all_sells+sell],day=end[q];
            const double *r=data+(long long)q*6;
            // First sale strictly beyond a cutoff: mark that position at the cutoff.
            // If the fill is later as well, the precomputed factor is exactly one.
            if(day>cut22 && p22<0.)p22=nav*earlier[2*q];
            if(day>cut23 && p23<0.)p23=nav*earlier[2*q+1];
            if(day>early && tr<0.)tr=nav*r[4];
            if(day>mid && screen<0.)screen=nav*r[5];
            dd=fmax(dd,r[3]);
            double low=nav*r[1];
            if(low<peak*(1.-dd))dd=fmax(dd,1.-low/peak);
            peak=fmax(peak,nav*r[2]);
            if(day<days-1){
                nc++;
                nw+=int(r[0]>1.+1.e-12);
                n22+=int(day<=cut22);
                n23+=int(day<=cut23);
                ne+=int(day<=early);
                n25+=int(day>early && day<=mid);
            }
            nav*=r[0];
            i=lookup[day];
        }
        Account &a=output[(long long)b*width+j];
        a.nav=nav;a.dd=dd;a.tr=tr<0.?nav:tr;a.mid=screen<0.?nav:screen;
        a.closed=nc;a.wins=nw;a.early=ne;a.in25=n25;
        double score[4]={n22>=14?(p22<0.?nav:p22):-1.,
                         n23>=27?(p23<0.?nav:p23):-1.,
                         ne>=40?a.tr:-1.,ne+n25>=54?a.mid:-1.};
        #pragma unroll
        for(int y=0;y<4;y++){
            if(score[y]>top[y] || (score[y]==top[y] && sell<winner[y])){
                top[y]=score[y];winner[y]=sell;
            }
        }
    }
    int warp=lane>>5,offset=lane&31;
    #pragma unroll
    for(int y=0;y<4;y++){
        double z=top[y];int id=winner[y];
        for(int shift=16;shift>0;shift/=2){
            double other=__shfl_down_sync(0xffffffff,z,shift);
            int idx=__shfl_down_sync(0xffffffff,id,shift);
            if(other>z || (other==z && idx<id)){z=other;id=idx;}
        }
        if(!offset){best[y][warp]=z;picked[y][warp]=id;}
    }
    __syncthreads();
    if(lane<4){
        int y=lane,pos=b*8+y*2;
        double z=first?-1.:yearly[pos];
        int id=first?-1:(int)yearly[pos+1];
        for(int i=0;i<8;i++){
            double other=best[y][i];int idx=picked[y][i];
            if(other>z || (other==z && idx<id)){z=other;id=idx;}
        }
        yearly[pos]=z;yearly[pos+1]=id;
    }
}

extern "C" __global__ void paired_count(
    const Account * __restrict__ lhs, const int * __restrict__ lb,const int * __restrict__ ls,
    const Account * __restrict__ rhs, const int * __restrict__ rb,const int * __restrict__ rs,
    const int * __restrict__ entry,const int * __restrict__ exit,int * __restrict__ out,
    int lwidth,int rwidth,int first,int total) {
    int g=blockIdx.x,z=blockIdx.y;
    int from=entry[g],to=entry[g+1],low=exit[z],size=exit[z+1]-low;
    int n[15]={0};
    for(int u=threadIdx.x;u<(to-from)*size;u+=blockDim.x){
        int i=from+u/size,j=low+u%size;
        const Account a=lhs[lb[i]*lwidth+ls[j]],b=rhs[rb[i]*rwidth+rs[j]];
        bool higher=b.nav>a.nav+1.e-10;
        int left=(int)a.wins*max(1,(int)b.closed),right=(int)b.wins*max(1,(int)a.closed);
        int closed=min((int)a.closed,(int)b.closed);
        bool stronger=higher && b.dd<=a.dd+1.e-12 && right>=left && closed>0;
        bool many=closed>=80;
        bool early=a.early>=40 && b.early>=40;
        bool last=a.closed-a.early-a.in25>=10 && b.closed-b.early-b.in25>=10;
        bool later=b.nav/b.tr>a.nav/a.tr+1.e-10;
        n[0]++;
        n[1]+=higher;
        n[2]+=fabs(b.nav-a.nav)<=1.e-10;
        n[3]+=b.dd<a.dd-1.e-12;
        n[4]+=right>left;
        n[5]+=stronger;
        n[6]+=many;
        n[7]+=many && stronger;
        n[8]+=early;
        n[9]+=early && later;
        n[10]+=last;
        n[11]+=last && b.nav/b.mid>a.nav/a.mid+1.e-10;
        n[12]+=b.nav>1.+1.e-10;
        n[13]+=early && b.tr>a.tr+1.e-10;
        n[14]+=many && later;
    }
    __shared__ int warp[15][8];
    int w=threadIdx.x>>5,l=threadIdx.x&31;
    #pragma unroll
    for(int k=0;k<15;k++){
        int v=n[k];
        for(int s=16;s>0;s/=2)v+=__shfl_down_sync(0xffffffff,v,s);
        if(l==0)warp[k][w]=v;
    }
    __syncthreads();
    if(threadIdx.x<15){
        int k=threadIdx.x;
        int sum=0;
        for(int i=0;i<8;i++)sum+=warp[k][i];
        out[(g*total+first+z)*15+k]=sum;
    }
}
