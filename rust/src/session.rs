//! Finite experimental sessions. Mapping is frozen per session; no audio-clock correction.
use crate::{clock::Mapping,JitterBuffer,Packet,Insert,Playout,PacketError,Timeline,RATE};
#[derive(Debug,Clone,Copy)]
pub struct Session {
    pub master_origin_ns:u64,
    pub total_frames:u64,
    pub packet_us:u64,
    pub lead_ms:u64,
    pub ssrc:u32,
}
impl Session {
    pub fn step(&self)->Option<usize>{
        if ![1000,2500,3000,5000,7500].contains(&self.packet_us) ||
            !(1..=200).contains(&self.lead_ms) || !(1..=6).contains(&self.ssrc) ||
            self.total_frames==0 || self.total_frames>RATE*300{return None;}
        let step=RATE*self.packet_us/1_000_000;
        (self.total_frames%step==0).then_some(step as usize)
    }
}
pub struct Receiver {
    session:Session,
    mapping:Mapping,
    buffer:JitterBuffer,
    timeline:Timeline,
    deadline_rejected:u64,
}
impl Receiver {
    pub fn new(session:Session,mapping:Mapping,local_now:u64)->Result<Self,&'static str>{
        let step=session.step().ok_or("invalid session")?;
        if mapping.samples<4 || !mapping.estimated_uncertainty_ns.is_finite() ||
           mapping.estimated_uncertainty_ns<0.0 ||
           mapping.estimated_uncertainty_ns>session.lead_ms as f64*500_000.0{
            return Err("clock mapping insufficient");
        }
        let anchor=mapping.local_ns(mapping.anchor_master_ns).ok_or("invalid clock mapping")?;
        if anchor>local_now || local_now-anchor>5_000_000_000{return Err("stale clock mapping");}
        let origin=mapping.local_ns(session.master_origin_ns).ok_or("origin overflow")?;
        if origin<=local_now || origin-local_now>120_000_000_000{return Err("origin outside future window");}
        let timeline=Timeline::new(session.master_origin_ns,session.lead_ms*1_000_000);
        mapping.local_ns(timeline.deadline_ns(session.total_frames).ok_or("deadline overflow")?).ok_or("mapping overflow")?;
        let capacity=((session.lead_ms*48+step as u64-1)/step as u64+8) as usize;
        Ok(Self{session,mapping,buffer:JitterBuffer::new(step,session.total_frames,session.ssrc,capacity)?,timeline,deadline_rejected:0})
    }
    pub fn deadline(&self,frame:u64)->Option<u64>{self.mapping.local_ns(self.timeline.deadline_ns(frame)?)}
    pub fn next_deadline(&self)->Option<u64>{
        if self.buffer.next_frame()>=self.session.total_frames{return None;}
        self.deadline(self.buffer.next_frame())
    }
    pub fn insert(&mut self,bytes:&[u8],now:u64)->Insert{
        if let Ok(p)=Packet::parse(bytes){
            let f=p.frame as u64;
            let step=self.buffer.packet_bytes()/4;
            if p.ssrc==self.session.ssrc && p.frames()==step && f<self.session.total_frames &&
                f%step as u64==0 && p.sequence==(f/step as u64) as u16 &&
                self.deadline(f).map_or(true,|d|now>d){
                self.deadline_rejected+=1;return Insert::Late;
            }
        }
        self.buffer.insert(bytes)
    }
    pub fn take(&mut self,now:u64,out:&mut [u8])->Result<Option<Playout>,PacketError>{
        match self.next_deadline(){
            None=>Ok(Some(Playout::Finished)),
            Some(d) if now<d=>Ok(None),
            Some(_)=>self.buffer.take_due(out).map(Some)
        }
    }
    pub fn stats(&self)->crate::Stats{self.buffer.stats()}
    pub fn deadline_rejected(&self)->u64{self.deadline_rejected}
    pub fn next_frame(&self)->u64{self.buffer.next_frame()}
    pub fn packet_bytes(&self)->usize{self.buffer.packet_bytes()}
}
#[cfg(test)]
mod tests{
    use super::*;
    fn config()->Session{Session{master_origin_ns:12_000_000_000,total_frames:96,packet_us:1000,lead_ms:10,ssrc:1}}
    fn mapping()->Mapping{Mapping{anchor_master_ns:10_000_000_000,offset_ns:2_000_000_000,drift_ppm:50.0,min_rtt_ns:100_000,samples:8,estimated_uncertainty_ns:100_000.0}}
    #[test]fn mapped_deadline_and_gate(){
        let mut r=Receiver::new(config(),mapping(),12_100_000_000).unwrap();
        let d=r.next_deadline().unwrap();assert_eq!(d,14_010_100_500);
        let mut out=[0u8;192];assert_eq!(r.take(d-1,&mut out),Ok(None));
        assert_eq!(r.take(d,&mut out),Ok(Some(Playout::Silence)));
        assert_eq!(r.next_deadline(),Some(d+1_000_050));
    }
    #[test]fn rejects_stale_and_excess_uncertainty(){
        assert!(Receiver::new(config(),mapping(),18_000_000_000).is_err());
        let mut m=mapping();m.estimated_uncertainty_ns=6_000_000.0;
        assert!(Receiver::new(config(),m,12_100_000_000).is_err());
    }
}
