    // Each block has the same buy proposal. Average over every exit before selecting an entry.
    F sums[10]={};
    if(tid<sales){
        const I passes=early?2:1;
        for(I i=0;i<passes;i++){
            I e=next[i==0 ? 0 : cuts[2]+1],n=0,w=0;
            F cash=1,peak=1,dd=0;
            const I steps=early?1:5;
            for(I t=0;t<steps;t++){
                const I until=early||t==4 ? length : cuts[t];
                while(e>=0) {
                    I key=ids[e*sales+tid], d=sale[key];
                    if(d>until)break;
                    double4 x=path[key];
                    dd=hi(dd,hi(x.w,1-cash*x.y/peak));
                    peak=hi(peak,cash*x.z);
                    cash*=x.x;
                    if(d<length){n++;w+=(x.x>1+1.e-12);}
                    e=cash>0?next[d]:-1;
                }
                F end=cash,loss=dd;
                if(e>=0 && when[e]<until){
                    double4 a=marks[e*4+t];
                    end*=a.x;
                    loss=hi(loss,hi(a.w,1-cash*a.y/peak));
                }
                F u=log2(hi(end,0x1p-32))+10.*(w-.5*n)/(n+20.)-10.*loss;
                sums[2*(t+i)]=u;
                sums[2*(t+i)+1]=u*u;
            }
        }
    }
    I terms=early?4:10;
    for(I q=0;q<terms;q++){
        F v=sums[q];
        #pragma unroll
        for(I s=16;s>0;s>>=1) v+=__shfl_down_sync(ALL,v,s);
        if(lane==0)val[q][warp]=v;
    }
    __syncthreads();
    if(warp<terms){
        F v=lane<NW ? val[warp][lane] : 0.;
        #pragma unroll
        for(I s=16;s>0;s>>=1)v+=__shfl_down_sync(ALL,v,s);
        if(lane==0)values[r*terms+warp]=v/sales;
    }
}
