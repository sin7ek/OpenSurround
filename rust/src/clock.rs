//! Four-timestamp clock mapping for independent monotonic clocks.
//! Offset is local minus master. No wall-clock timestamps.
#[derive(Debug,Clone,Copy)]
pub struct Exchange {
    pub local_send_ns:u64,
    pub master_receive_ns:u64,
    pub master_send_ns:u64,
    pub local_receive_ns:u64,
}
#[derive(Debug,Clone,Copy,PartialEq)]
pub struct Observation {
    pub master_mid_ns:u64,
    pub local_minus_master_ns:i64,
    pub rtt_ns:u64,
}
impl Exchange {
    pub fn observation(self)->Option<Observation>{
        let local=self.local_receive_ns.checked_sub(self.local_send_ns)?;
        let remote=self.master_send_ns.checked_sub(self.master_receive_ns)?;
        let rtt=local.checked_sub(remote)?;
        let offset=(i128::from(self.local_send_ns)-i128::from(self.master_receive_ns)
            +i128::from(self.local_receive_ns)-i128::from(self.master_send_ns))/2;
        Some(Observation{master_mid_ns:self.master_receive_ns+remote/2,
            local_minus_master_ns:i64::try_from(offset).ok()?,rtt_ns:rtt})
    }
}
#[derive(Debug,Clone,Copy)]
pub struct Mapping {
    pub anchor_master_ns:u64,
    pub offset_ns:i64,
    pub drift_ppm:f64,
    pub min_rtt_ns:u64,
    pub samples:usize,
    /// Residual plus half observed RTT, diagnostic only; not a guaranteed error bound.
    pub estimated_uncertainty_ns:f64,
}
impl Mapping {
    pub fn local_ns(&self,master_ns:u64)->Option<u64>{
        if !self.drift_ppm.is_finite() || self.drift_ppm.abs()>1000.0 {return None;}
        let delta=i128::from(master_ns)-i128::from(self.anchor_master_ns);
        let correction=(delta as f64*self.drift_ppm/1e6).round() as i128;
        u64::try_from(i128::from(master_ns)+i128::from(self.offset_ns)+correction).ok()
    }
}
/// Fixed-size rolling observations; select low-RTT samples for regression.
/// Re-estimation is control-plane work, not an audio callback.
pub struct Estimator {
    samples:[Option<Observation>;128],
    next:usize,
}
impl Default for Estimator {
    fn default()->Self {Self{samples:[None;128],next:0}}
}
impl Estimator {
    pub fn observe(&mut self,exchange:Exchange)->bool{
        let Some(o)=exchange.observation() else{return false;};
        if o.rtt_ns>100_000_000{return false;}
        self.samples[self.next]=Some(o);
        self.next=(self.next+1)%self.samples.len();
        true
    }
    pub fn selected_count(&self)->usize{
        let Some(min)=self.samples.iter().flatten().map(|o|o.rtt_ns).min() else{return 0;};
        self.samples.iter().flatten().filter(|o|o.rtt_ns<=min.saturating_add(2_000_000)).count()
    }
    pub fn estimate(&self)->Option<Mapping>{
        let min=self.samples.iter().flatten().map(|o|o.rtt_ns).min()?;
        let limit=min.saturating_add(2_000_000);
        let anchor=self.samples.iter().flatten().filter(|o|o.rtt_ns<=limit).map(|o|o.master_mid_ns).max()?;
        let rows:Vec<_>=self.samples.iter().flatten().filter(|o|o.rtt_ns<=limit).collect();
        if rows.len()<4{return None;}
        let n=rows.len() as f64;
        let x=|o:&Observation| (i128::from(o.master_mid_ns)-i128::from(anchor)) as f64;
        let base=rows[0].local_minus_master_ns;
        let y=|o:&Observation| (i128::from(o.local_minus_master_ns)-i128::from(base)) as f64;
        let mx=rows.iter().map(|o|x(o)).sum::<f64>()/n;
        let my=rows.iter().map(|o|y(o)).sum::<f64>()/n;
        let span=anchor-rows.iter().map(|o|o.master_mid_ns).min()?;
        let var=rows.iter().map(|o|(x(o)-mx).powi(2)).sum::<f64>();
        let slope=if span>=5_000_000_000 && var>0.0 {
            rows.iter().map(|o|(x(o)-mx)*(y(o)-my)).sum::<f64>()/var
        }else{0.0};
        if !slope.is_finite()||slope.abs()>0.001{return None;}
        let intercept=my-slope*mx;
        let residual=rows.iter().map(|o|(y(o)-intercept-slope*x(o)).abs()+o.rtt_ns as f64/2.0).fold(0.0,f64::max);
        let offset=i64::try_from(i128::from(base)+intercept.round() as i128).ok()?;
        Some(Mapping{anchor_master_ns:anchor,offset_ns:offset,drift_ppm:slope*1e6,
            min_rtt_ns:min,samples:rows.len(),estimated_uncertainty_ns:residual})
    }
}

#[cfg(test)]
mod tests{
    use super::*;
    fn exchange(master:u64,offset:i64,rtt:u64)->Exchange{
        let local=(i128::from(master)+i128::from(offset)) as u64;
        Exchange{local_send_ns:local-rtt/2,master_receive_ns:master,
            master_send_ns:master+100_000,local_receive_ns:local+100_000+rtt/2}
    }
    #[test] fn offset_and_rtt(){
        let o=exchange(10_000_000_000,-2_000_000_000,4_000_000).observation().unwrap();
        assert_eq!(o.local_minus_master_ns,-2_000_000_000);assert_eq!(o.rtt_ns,4_000_000);
    }
    #[test] fn drift_and_outlier(){
        let mut e=Estimator::default();
        for i in 0..20u64{
            assert!(e.observe(exchange(10_000_000_000+i*1_000_000_000,2_000_000_000+i as i64*50_000,2_000_000)));
        }
        e.observe(exchange(30_000_000_000,2_500_000_000,50_000_000));
        let m=e.estimate().unwrap();
        assert!((m.drift_ppm-50.0).abs()<0.01);
        assert_eq!(m.samples,20);
        assert!((m.local_ns(31_000_000_000).unwrap() as i64-33_001_050_000).abs()<10);
    }
    #[test] fn adaptive_window_preserves_early_minimum(){
        let mut e=Estimator::default();
        for i in 0..128u64 {
            let rtt=if [0,40,80,120].contains(&i){2_000_000}else{20_000_000};
            e.observe(exchange(10_000_000_000+i*250_000_000,2_000_000_000,rtt));
            if i<120 {assert!(e.estimate().is_none());}
        }
        assert_eq!(e.selected_count(),4);
        assert_eq!(e.estimate().unwrap().samples,4);
    }
    #[test] fn adaptive_window_does_not_relax_rtt_filter(){
        let mut e=Estimator::default();
        for i in 0..128u64 {
            e.observe(exchange(10_000_000_000+i*250_000_000,2_000_000_000,if i==0{2_000_000}else{20_000_000}));
        }
        assert_eq!(e.selected_count(),1);
        assert!(e.estimate().is_none());
    }
    #[test] fn invalid_and_insufficient(){
        let mut e=Estimator::default();
        assert!(!e.observe(Exchange{local_send_ns:10,local_receive_ns:9,master_receive_ns:0,master_send_ns:0}));
        assert!(e.estimate().is_none());
    }
}
