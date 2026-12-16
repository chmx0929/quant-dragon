// Compare each feasible account on the same three statistics as the daily reference.
// Track a fraction for the low relative to the previous peak. Division occurs once.
        double nav=1.,peak=1.,low=1.,top=1.,inside=0.;
        int nc=0,nw=0;
        int eid=jump[0];
        while(eid>=0){
            int r=outcomes[eid*m+s];
            int end=last[r];
            const double *row=record+(long long)r*6;
            double minValue=nav*row[1];
            if (minValue*top < low*peak) {
                low=minValue;
                top=peak;
            }
            inside=fmax(inside,row[3]);
            peak=fmax(peak,nav*row[2]);
            if(end<nday-1){
                ++nc;
                nw+=int(row[0]>1.+1.e-12);
            }
            nav*=row[0];
            eid=jump[end];
        }
        double dd=fmax(inside,1.-low/top);
        bool risk=nc>0 && dd<=BASE_DD+1e-12;
        bool better=nav>BASE_NAV+1.e-10;
        bool wins=nw*BASE_N>=BASE_W*nc && nc>0;
        bool beats=better && risk && wins;
        up+=better?weight[s]:0;
        good+=beats?weight[s]:0;
        qualified+=risk?weight[s]:0;
        double keep=nearbyint((1.-dd)*1.e11)*1.e-11;
        double v[5]={nav,
                     risk?nav:-1.,
                     better && wins?keep:-1.e9,
                     better && risk?double(nw)/double(nc):-1.,
                     beats?nav:-1.};
