    F score[Q];
    #pragma unroll
    for(I k=0;k<Q;k++)score[k]=-1;
    I n=0,w=0;
    F cash=1;
    bool over=false, strict=false, years=false;
    if(tid<sales) {
        F peak=1,dd=0,year=1, recent=1,top=1,late=0,annual=1,change=1;
        I fewest=100000, before=0,last=0,lastw=0;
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
                }
                dd=hi(dd,hi(trade.w,1-cash*trade.y/peak));
                peak=hi(peak,cash*trade.z);
                cash*=trade.x;
                if(d<length){n++;w+=(trade.x>1+1e-12);}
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
                if(n>=12*(1+y-first) && fewest>=4 && w*5>=3*n && loss<=.20+1e-12)score[y]=end;
                if(y==2 || y==3)score[y+3]=end;
            }
            if(y==2){last=n;lastw=w;}
            if(y==3)annual=change;
            before=n;
            year=end;
        }
        F rate=F(w)/max(n,1), later=F(w-lastw)/max(n-last,1);
        if(n && w*20>=13*n && dd<=.15+1e-12)score[7]=cash;
        score[8]=cash;
        over=cash>ref[0]+1e-10;
        if(dd<=ref[1]+1e-12)score[9]=cash;
        if(over && rate>=ref[2]-1e-12 && dd<=ref[1]+1e-12){
            score[10]=cash;
            strict=(rate>ref[2]+1e-12 && dd<ref[1]-1e-12);
            if(recent>ref[3]+1e-10 && late<=ref[4]+1e-12 && later>=ref[5]-1e-12){
                score[11]=cash;
                years=(annual>ref[6]+1e-10 && change>ref[7]+1e-10);
            }
        }
        if(over && dd<=ref[1]+1e-12)score[12]=rate;
        if(over && rate>=ref[2]-1e-12)score[13]=1-dd;
    }
    I counts[COUNTS]={n>0,over,strict,score[10]>=0,score[11]>=0,years,tid<sales};
