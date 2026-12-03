//! Portable RTP L16 receive primitives. Session-relative timestamps; no clock mapping or audio backend.
pub mod clock;
pub mod session;
pub const RATE: u64 = 48000;
pub const MAX_PAYLOAD: usize = 1460;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PacketError { Header, Length, Stream, Timestamp }

#[derive(Debug)]
pub struct Packet<'a> {
    pub sequence: u16,
    pub frame: u32,
    pub ssrc: u32,
    pub payload: &'a [u8],
}

impl<'a> Packet<'a> {
    pub fn parse(bytes: &'a [u8]) -> Result<Self, PacketError> {
        if bytes.len() < 16 || bytes.len() > 12 + MAX_PAYLOAD || (bytes.len()-12)%4 != 0 {
            return Err(PacketError::Length);
        }
        if bytes[0] != 0x80 || bytes[1] != 96 { return Err(PacketError::Header); }
        Ok(Self {
            sequence: u16::from_be_bytes([bytes[2],bytes[3]]),
            frame: u32::from_be_bytes(bytes[4..8].try_into().unwrap()),
            ssrc: u32::from_be_bytes(bytes[8..12].try_into().unwrap()),
            payload: &bytes[12..],
        })
    }

    pub fn frames(&self) -> usize { self.payload.len()/4 }

    pub fn copy_le(&self, out: &mut [u8]) -> Result<(), PacketError> {
        if out.len() != self.payload.len() { return Err(PacketError::Length); }
        for (src,dst) in self.payload.chunks_exact(2).zip(out.chunks_exact_mut(2)) {
            dst[0]=src[1]; dst[1]=src[0];
        }
        Ok(())
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Insert { Accepted, Reordered, Duplicate, Late, TooFar, Invalid }
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Playout { Audio, Silence, Finished }

#[derive(Debug, Default, Clone, Copy, PartialEq, Eq)]
pub struct Stats {
    pub accepted: u64,
    pub reordered: u64,
    pub duplicates: u64,
    pub late: u64,
    pub too_far: u64,
    pub invalid: u64,
    pub played: u64,
    pub concealed: u64,
    pub high_water: usize,
}

/// One owner, fixed storage, no allocation in insert or take_due.
/// Absolute sample offsets within one bounded test session (not generic RTP timestamp unwrap).
pub struct JitterBuffer {
    step: usize,
    total: u64,
    ssrc: u32,
    next: u64,
    highest: Option<u64>,
    slots: Vec<Option<u64>>,
    data: Vec<u8>,
    occupied: usize,
    stats: Stats,
}

impl JitterBuffer {
    pub fn new(step: usize, total: u64, ssrc: u32, capacity: usize) -> Result<Self, &'static str> {
        if step == 0 || step > MAX_PAYLOAD/4 || total == 0 || total > u32::MAX as u64
            || total % step as u64 != 0 || ssrc == 0 || !(1..=4096).contains(&capacity) {
            return Err("Invalid jitter buffer configuration");
        }
        Ok(Self {step,total,ssrc,next:0,highest:None,slots:vec![None;capacity],
            data:vec![0;capacity*step*4],occupied:0,stats:Stats::default()})
    }
    pub fn next_frame(&self)->u64 {self.next}
    pub fn occupancy(&self)->usize {self.occupied}
    pub fn stats(&self)->Stats {self.stats}
    pub fn packet_bytes(&self)->usize {self.step*4}
    pub fn insert(&mut self, bytes:&[u8])->Insert {
        let p=match Packet::parse(bytes) {
            Ok(p)=>p, Err(_)=>{self.stats.invalid+=1;return Insert::Invalid;}
        };
        let f=p.frame as u64;
        if p.ssrc!=self.ssrc || p.frames()!=self.step || f>=self.total ||
            f%self.step as u64!=0 || p.sequence!=(f/self.step as u64) as u16 {
            self.stats.invalid+=1;return Insert::Invalid;
        }
        if f<self.next {self.stats.late+=1;return Insert::Late;}
        let index=f/self.step as u64;
        if (f-self.next)/self.step as u64>=self.slots.len() as u64 {
            self.stats.too_far+=1;return Insert::TooFar;
        }
        let slot=(index%self.slots.len() as u64) as usize;
        if self.slots[slot].is_some() {self.stats.duplicates+=1;return Insert::Duplicate;}
        let n=self.packet_bytes();
        p.copy_le(&mut self.data[slot*n..(slot+1)*n]).unwrap();
        self.slots[slot]=Some(f);
        self.occupied+=1;
        self.stats.high_water=self.stats.high_water.max(self.occupied);
        self.stats.accepted+=1;
        let reorder=self.highest.map_or(false,|h|f<h);
        self.highest=Some(self.highest.map_or(f,|h|h.max(f)));
        if reorder {self.stats.reordered+=1;Insert::Reordered} else {Insert::Accepted}
    }
    /// Caller must invoke exactly once at each mapped playout deadline.
    /// Missing packets yield silence of identical duration; the timeline never shifts.
    pub fn take_due(&mut self, out:&mut [u8])->Result<Playout,PacketError> {
        let n=self.packet_bytes();
        if out.len()!=n {return Err(PacketError::Length);}
        if self.next==self.total {return Ok(Playout::Finished);}
        let slot=((self.next/self.step as u64)%self.slots.len() as u64) as usize;
        let result=if self.slots[slot]==Some(self.next) {
            out.copy_from_slice(&self.data[slot*n..(slot+1)*n]);
            self.slots[slot]=None;self.occupied-=1;self.stats.played+=1;Playout::Audio
        } else {
            out.fill(0);self.stats.concealed+=1;Playout::Silence
        };
        self.next+=self.step as u64;
        Ok(result)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn packet(frame:u32,step:usize,ssrc:u32)->Vec<u8>{
        let mut b=vec![0;12+step*4];b[0]=0x80;b[1]=96;
        b[2..4].copy_from_slice(&((frame/step as u32) as u16).to_be_bytes());
        b[4..8].copy_from_slice(&frame.to_be_bytes());b[8..12].copy_from_slice(&ssrc.to_be_bytes());
        for p in b[12..].chunks_exact_mut(2){p.copy_from_slice(&[0x12,0x34]);} b
    }
    #[test] fn reorder_duplicate_and_conceal(){
        let mut j=JitterBuffer::new(48,192,1,3).unwrap();let mut out=[0;192];
        assert_eq!(j.insert(&packet(48,48,1)),Insert::Accepted);
        assert_eq!(j.insert(&packet(0,48,1)),Insert::Reordered);
        assert_eq!(j.insert(&packet(48,48,1)),Insert::Duplicate);
        assert_eq!(j.insert(&packet(144,48,1)),Insert::TooFar);
        assert_eq!(j.take_due(&mut out),Ok(Playout::Audio));assert_eq!(&out[..2],&[0x34,0x12]);
        assert_eq!(j.insert(&packet(144,48,1)),Insert::Accepted);
        assert_eq!(j.take_due(&mut out),Ok(Playout::Audio));
        assert_eq!(j.take_due(&mut out),Ok(Playout::Silence));assert!(out.iter().all(|v|*v==0));
        assert_eq!(j.insert(&packet(96,48,1)),Insert::Late);
        assert_eq!(j.take_due(&mut out),Ok(Playout::Audio));
        assert_eq!(j.take_due(&mut out),Ok(Playout::Finished));
        assert_eq!(j.stats().concealed,1);assert_eq!(j.stats().played,3);
        assert_eq!(j.occupancy(),0);
    }
    #[test] fn invalid_and_wrap(){
        let mut j=JitterBuffer::new(1,65538,9,2).unwrap();let mut out=[0;4];
        assert_eq!(j.insert(&packet(0,1,8)),Insert::Invalid);
        assert_eq!(j.insert(&[0;12]),Insert::Invalid);
        for f in 0..65538 {
            assert_eq!(j.insert(&packet(f,1,9)),Insert::Accepted);
            assert_eq!(j.take_due(&mut out),Ok(Playout::Audio));
        }
        assert_eq!(j.stats().played,65538);
    }
    #[test] fn bounded_configuration(){
        assert!(JitterBuffer::new(0,100,1,3).is_err());
        assert!(JitterBuffer::new(48,100,1,3).is_err());
        assert!(JitterBuffer::new(48,96,1,4097).is_err());
    }
}

/// Sample-indexed schedule on an already mapped local monotonic clock.
/// This deliberately does not estimate inter-device clock offset or drift.
#[derive(Debug, Clone, Copy)]
pub struct Timeline {
    origin_ns: u64,
    lead_ns: u64,
}
impl Timeline {
    pub fn new(origin_ns:u64,lead_ns:u64)->Self {Self{origin_ns,lead_ns}}
    pub fn deadline_ns(&self,frame:u64)->Option<u64> {
        let offset=u64::try_from(u128::from(frame)*1_000_000_000/u128::from(RATE)).ok()?;
        self.origin_ns.checked_add(self.lead_ns)?.checked_add(offset)
    }
    pub fn is_due(&self,frame:u64,now_ns:u64)->bool {
        self.deadline_ns(frame).map_or(false,|deadline|now_ns>=deadline)
    }
}

#[cfg(test)]
mod timeline_tests {
    use super::*;
    #[test] fn sample_anchored_deadlines() {
        let t=Timeline::new(1_000_000_000,20_000_000);
        assert_eq!(t.deadline_ns(0),Some(1_020_000_000));
        assert_eq!(t.deadline_ns(240),Some(1_025_000_000));
        assert_eq!(t.deadline_ns(48_000*300),Some(301_020_000_000));
        assert!(!t.is_due(240,1_024_999_999));
        assert!(t.is_due(240,1_025_000_000));
    }
    #[test] fn overflow_is_rejected() {
        assert_eq!(Timeline::new(u64::MAX,1).deadline_ns(0),None);
    }
}

#[cfg(any(target_os="linux",target_os="android"))]
pub mod network;
