// One common cardinal scale. Ranking is unchanged by the positive offset.
        bool done=nc>0 && nav>0.;
        double g=log2(nav);
        double hit=(nw-.5*nc)*10./(nc+20.);
        double loss=10.*dd;
        double base=g+hit-loss;
        double v[5]={nav,
            done?1024.+nearbyint(base*1.e8)*1.e-8:-1.,
            done?1024.+nearbyint((base+g)*1.e8)*1.e-8:-1.e9,
            done?1024.+nearbyint((base+hit)*1.e8)*1.e-8:-1.,
            done?1024.+nearbyint((base-loss)*1.e8)*1.e-8:-1.};
        up+=nav>BASE_NAV+1.e-10?weight[s]:0;
        good+=v[1]>BASE_SCORE?weight[s]:0;
        qualified+=done?weight[s]:0;
