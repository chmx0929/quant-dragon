    F score[Q];
    #pragma unroll
    for(I k=0;k<Q;k++)score[k]=-1;
    I n=0,w=0;
    F cash=1,dd=0;
    if(tid<sales) {
        F peak=1;
        I e=next[0];
        #pragma unroll 1
        for(I y=0;y<5;y++) {
            const I until=y==4 ? length:cuts[y];
            while(e>=0){
                I key=ids[e*sales+tid];
                I d=sale[key];
                if(d>until)break;
                double4 trade=path[key];
                dd=hi(dd,hi(trade.w,1-cash*trade.y/peak));
                peak=hi(peak,cash*trade.z);
                cash*=trade.x;
                if(d<length){n++;w+=(trade.x>1+1e-12);}
                e=cash>0 ? next[d]:-1;
            }
            F end=cash,loss=dd;
            if(e>=0 && when[e]<until){
                double4 piece=marks[e*4+y];
                end*=piece.x;
                loss=hi(loss,hi(piece.w,1-cash*piece.y/peak));
            }
            if(y>=first && n>0 && end>0){
                F g=log2(end),v=(w-0.5*n)*10./(n+20.),d=loss*10.;
                F b=g+v-d;
                score[y]=1024.+nearbyint(b*1.e8)*1.e-8;
                if(y>=2) {
                    I p=5+3*(y-2);
                    score[p  ]=1024.+nearbyint((b+g)*1.e8)*1.e-8;
                    score[p+1]=1024.+nearbyint((b+v)*1.e8)*1.e-8;
                    score[p+2]=1024.+nearbyint((b-d)*1.e8)*1.e-8;
                }
            }
        }
    }
    I counts[COUNTS]={n>0,tid<sales && cash>ref[0]+1.e-10,n>0 && w*2>n,n>0 && dd<ref[1]-1.e-12,n>0 && F(w)>ref[2]*n+1.e-12,tid<sales && cash==0,tid<sales};
