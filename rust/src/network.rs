//! Shared finite V3 client for Linux and Android. Trusted LAN only.
use crate::{clock::{Estimator,Exchange},session::{Session,Receiver},Playout};
use std::{io,net::UdpSocket,time::Duration};
use sha2::{Sha256,Digest};
use serde_json::json;
fn now()->io::Result<u64>{
    let mut t=libc::timespec{tv_sec:0,tv_nsec:0};
    if unsafe{libc::clock_gettime(libc::CLOCK_MONOTONIC,&mut t)}!=0{return Err(io::Error::last_os_error());}
    Ok(t.tv_sec as u64*1_000_000_000+t.tv_nsec as u64)
}
fn get(b:&[u8],i:usize)->u64{u64::from_be_bytes(b[i..i+8].try_into().unwrap())}
fn put(b:&mut[u8],i:usize,v:u64){b[i..i+8].copy_from_slice(&v.to_be_bytes());}
fn sample(f:u64,c:u64)->i16{(((f*(17+c*6)+c*997)%4093) as i32-2046) as i16}
fn reference(total:u64,cancelled:&impl Fn()->bool)->Result<String,&'static str>{
    let mut h=Sha256::new();let mut b=[0u8;3840];for f in (0..total).step_by(960){if cancelled(){return Err("cancelled");}let n=(total-f).min(960) as usize;for i in 0..n{for c in 0..2{let at=i*4+c*2;b[at..at+2].copy_from_slice(&sample(f+i as u64,c as u64).to_le_bytes());}}h.update(&b[..n*4]);}
    Ok(format!("{:x}",h.finalize()))
}
pub fn receive_session(s:UdpSocket, cancelled:impl Fn()->bool, mut pcm:impl FnMut(&[u8])->Result<(),Box<dyn std::error::Error>>) -> Result<serde_json::Value,Box<dyn std::error::Error>> {
    let check=||if cancelled(){Err("cancelled")}else{Ok(())};
    check()?;
    let mut b=[0u8;2048];let mut est=Estimator::default();s.set_read_timeout(Some(Duration::from_millis(100)))?;
    let mut observations=Vec::new(); let mut responses=0; let mut valid=0; let mut timeouts=0; let mut accepted=0;
    let mut sent=0;let mut failure=None;let mut failure_stage="";
    const MIN_PROBES:u64=32;
    const MAX_PROBES:u64=128;
    let mut checkpoints=Vec::new();
    let started=std::time::Instant::now();
    for seq in 0..MAX_PROBES{
        check()?;
        let t1=now()?;b[..4].copy_from_slice(b"OSC1");put(&mut b,4,seq);put(&mut b,12,t1);match s.send(&b[..20]) {
            Ok(20)=>sent+=1,
            Ok(n)=>{failure=Some(format!("short clock send: {n}"));failure_stage="clock_send";break;},
            Err(e)=>{failure=Some(e.to_string());failure_stage="clock_send";break;}
        }
        match s.recv(&mut b){
            Ok(36) if &b[..4]==b"OSC1"&&get(&b,4)==seq&&get(&b,12)==t1=>{
                responses+=1; valid+=1;
                let e=Exchange{local_send_ns:t1,master_receive_ns:get(&b,20),master_send_ns:get(&b,28),local_receive_ns:now()?};
                let ok=est.observe(e); if ok {accepted+=1;}
                observations.push(json!({"seq":seq,"t1":e.local_send_ns,"t2":e.master_receive_ns,"t3":e.master_send_ns,"t4":e.local_receive_ns,"accepted":ok,"rtt_ns":e.observation().map(|o|o.rtt_ns),"offset_ns":e.observation().map(|o|o.local_minus_master_ns)}));
            },
            Ok(_)=>{responses+=1;},
            Err(e) if matches!(e.kind(),io::ErrorKind::WouldBlock|io::ErrorKind::TimedOut|io::ErrorKind::Interrupted)=>{timeouts+=1;},
            Err(e)=>{failure=Some(e.to_string());failure_stage="clock_receive";break;}
        }
        if (seq+1)>=MIN_PROBES && (seq+1)%16==0 {
            let candidate=est.estimate();
            checkpoints.push(json!({"probes":seq+1,"selected":est.selected_count(),"mapping_available":candidate.is_some()}));
            if candidate.is_some(){break;}
        }
        // Vary spacing to avoid repeatedly sampling the same Wi-Fi beacon phase.
        std::thread::sleep(Duration::from_millis(200+(seq*37)%101));
    }
    let mut rtts:Vec<u64>=observations.iter().filter(|v|v["accepted"].as_bool()==Some(true)).filter_map(|v|v["rtt_ns"].as_u64()).collect();
    rtts.sort_unstable();
    let selected=rtts.first().map(|m|rtts.iter().filter(|r|**r<=m.saturating_add(2_000_000)).count()).unwrap_or(0);
    let diagnostics=json!({"min_probes":MIN_PROBES,"max_probes":MAX_PROBES,"elapsed_ms":started.elapsed().as_millis(),"checkpoints":checkpoints,"requests_sent":sent,"responses_received":responses,"responses_valid":valid,"timeouts_or_interruptions":timeouts,"samples_accepted":accepted,"samples_selected":selected,"min_rtt_ns":rtts.first(),"median_rtt_ns":rtts.get(rtts.len()/2),"max_rtt_ns":rtts.last(),"observations":observations});
    if let Some(error)=failure{return Ok(json!({"qualified":false,"stage":failure_stage,"error":error,"clock_diagnostics":diagnostics}));}
    let mapping=match est.estimate(){Some(m)=>m,None=>return Ok(json!({"qualified":false,"stage":"clock_estimation","error":"clock estimation failed","failure_reason":if selected<4 {"insufficient_low_rtt_samples"} else {"regression_or_offset_rejected"},"clock_diagnostics":diagnostics}))};
    let nonce=now()?;let mut session=None;
    for _ in 0..5{
        check()?;
        b[..4].copy_from_slice(b"OSQ3");put(&mut b,4,nonce);if let Err(e)=s.send(&b[..12]){return Ok(json!({"qualified":false,"stage":"session_send","error":e.to_string(),"clock_diagnostics":diagnostics}));}
        match s.recv(&mut b){
            Ok(52) if &b[..4]==b"OSS3"&&get(&b,4)==nonce=>{
                let id=u32::try_from(get(&b,44))?;
                session=Some(Session{master_origin_ns:get(&b,12),total_frames:get(&b,20),packet_us:get(&b,28),lead_ms:get(&b,36),ssrc:id});break;
            },
            Ok(_)=>{},
            Err(e) if matches!(e.kind(),io::ErrorKind::WouldBlock|io::ErrorKind::TimedOut|io::ErrorKind::Interrupted)=>{},
            Err(e)=>return Ok(json!({"qualified":false,"stage":"session_receive","error":e.to_string(),"clock_diagnostics":diagnostics}))
        }
    }
    let cfg=match session{Some(c)=>c,None=>return Ok(json!({"qualified":false,"stage":"session_offer","error":"no session offer","clock_diagnostics":diagnostics}))};
    let mut rx=Receiver::new(cfg,mapping,now()?)?;
    let expected=reference(cfg.total_frames,&cancelled)?;
    check()?;
    if now()?+100_000_000>=mapping.local_ns(cfg.master_origin_ns).ok_or("origin overflow")?{return Err("preparation too slow".into());}
    b[..4].copy_from_slice(b"OSA3");put(&mut b,4,nonce);s.send(&b[..12])?;
    s.set_nonblocking(true)?;
    let mut out=vec![0;rx.packet_bytes()];let mut h=Sha256::new();let mut max=0u64;
    let mut poll=libc::pollfd{fd:std::os::fd::AsRawFd::as_raw_fd(&s),events:libc::POLLIN,revents:0};
    while let Some(due)=rx.next_deadline(){
        check()?;
        let n=now()?;
        if n>=due{
            max=max.max(n-due);
            match rx.take(n,&mut out).map_err(|_|"playout error")?{
                Some(Playout::Audio|Playout::Silence)=>{h.update(&out);pcm(&out)?;},_=>return Err("unexpected playout state".into())
            }
            continue;
        }
        match s.recv(&mut b){
            Ok(len)=>{rx.insert(&b[..len],now()?);},
            Err(e) if e.kind()==io::ErrorKind::WouldBlock=>{
                let remaining=due.saturating_sub(now()?).min(100_000_000);
                let ts=libc::timespec{tv_sec:0,tv_nsec:remaining as _};
                let rc=unsafe{libc::ppoll(&mut poll,1,&ts,std::ptr::null())};
                if rc<0&&io::Error::last_os_error().kind()!=io::ErrorKind::Interrupted{return Err(io::Error::last_os_error().into());}
            },
            Err(e) if e.kind()==io::ErrorKind::Interrupted=>{},
            Err(e)=>return Err(e.into())
        }
    }
    let stats=rx.stats();let actual=format!("{:x}",h.finalize());
    let qualified=actual==expected&&stats.concealed==0&&stats.invalid==0&&stats.too_far==0&&stats.late==0&&rx.deadline_rejected()==0&&max<=1_000_000;
    Ok(json!({"mode":"receive","qualified":qualified,"pcm_match":actual==expected,"sha256":actual,"expected_sha256":expected,
    "frames":rx.next_frame(),"played":stats.played,"concealed":stats.concealed,"invalid":stats.invalid,"overflow":stats.too_far,"late":stats.late+rx.deadline_rejected(),
    "max_playout_scheduler_slip_ms":max as f64/1e6,"mapping":{"offset_ns":mapping.offset_ns,"drift_ppm":mapping.drift_ppm,"samples":mapping.samples,"uncertainty_ns":mapping.estimated_uncertainty_ns},
    "clock_diagnostics":diagnostics,"packet_us":cfg.packet_us,"lead_ms":cfg.lead_ms,"min_rtt_ns":mapping.min_rtt_ns,"scope":"frozen clock mapping; scheduled PCM callback; no verified DAC timing"}))
}
