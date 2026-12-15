//! One explicitly configured peer, finite synthetic stream, trusted LAN only.
use opensurround_bench::{clock::{Estimator,Exchange},session::{Session,Receiver},Timeline,RATE,Playout};
use std::{env,io,net::{UdpSocket,SocketAddr},time::{Duration,Instant}};
use sha2::{Sha256,Digest};
use serde_json::json;
fn now()->io::Result<u64>{
    let mut t=libc::timespec{tv_sec:0,tv_nsec:0};
    if unsafe{libc::clock_gettime(libc::CLOCK_MONOTONIC,&mut t)}!=0{return Err(io::Error::last_os_error());}
    Ok(t.tv_sec as u64*1_000_000_000+t.tv_nsec as u64)
}
fn wait(t:u64)->io::Result<()>{
    let ts=libc::timespec{tv_sec:(t/1_000_000_000) as _,tv_nsec:(t%1_000_000_000) as _};
    loop{let r=unsafe{libc::clock_nanosleep(libc::CLOCK_MONOTONIC,libc::TIMER_ABSTIME,&ts,std::ptr::null_mut())};
        if r==0{return Ok(());}if r!=libc::EINTR{return Err(io::Error::from_raw_os_error(r));}}
}
fn get(b:&[u8],i:usize)->u64{u64::from_be_bytes(b[i..i+8].try_into().unwrap())}
fn put(b:&mut[u8],i:usize,v:u64){b[i..i+8].copy_from_slice(&v.to_be_bytes());}
fn sample(f:u64,c:u64)->i16{(((f*(17+c*6)+c*997)%4093) as i32-2046) as i16}
fn packet(b:&mut[u8],f:u64,step:usize){
    b[0]=128;b[1]=96;b[2..4].copy_from_slice(&((f/step as u64) as u16).to_be_bytes());
    b[4..8].copy_from_slice(&(f as u32).to_be_bytes());b[8..12].copy_from_slice(&1u32.to_be_bytes());
    for i in 0..step{for c in 0..2{let at=12+i*4+c*2;b[at..at+2].copy_from_slice(&sample(f+i as u64,c as u64).to_be_bytes());}}
}
fn reference(total:u64)->String{
    let mut h=Sha256::new();for f in 0..total{for c in 0..2{h.update(sample(f,c).to_le_bytes());}}
    format!("{:x}",h.finalize())
}
fn server(s:UdpSocket,seconds:u64,us:u64,lead:u64)->Result<(),Box<dyn std::error::Error>>{
    let mut b=[0u8;2048];let start=Instant::now();let end=start+Duration::from_secs(180);
    let (mut requests,mut responses,mut offers,mut ready,mut invalid)=(0u64,0u64,0u64,0u64,0u64);
    let mut last_status=Instant::now();
    println!("{}",json!({"event":"listening","bind":s.local_addr()?.to_string(),"peer":s.peer_addr()?.to_string(),"negotiation_timeout_s":180,"duration_s":seconds,"packet_us":us,"lead_ms":lead}));
    let mut origin=None;let mut nonce=0;
    s.set_read_timeout(Some(Duration::from_millis(100)))?;
    loop{
        if Instant::now()>=end{
            println!("{}",json!({"event":"negotiation_timeout","clock_requests":requests,"clock_responses":responses,"session_offers":offers,"ready":ready,"invalid":invalid,"elapsed_ms":start.elapsed().as_millis(),"reason":if requests==0{"no_clock_requests"}else if offers==0{"no_session_request"}else{"no_ready_ack"}}));
            return Err("session negotiation timeout".into());
        }
        if last_status.elapsed()>=Duration::from_secs(2){
            println!("{}",json!({"event":"waiting","clock_requests":requests,"clock_responses":responses,"session_offers":offers,"ready":ready,"invalid":invalid,"elapsed_ms":start.elapsed().as_millis()}));
            last_status=Instant::now();
        }
        match s.recv(&mut b){
            Ok(20) if &b[..4]==b"OSC1"=>{let t2=now()?;requests+=1;let seq=get(&b,4);let t1=get(&b,12);put(&mut b,20,t2);let t3=now()?;put(&mut b,28,t3);s.send(&b[..36])?;responses+=1;println!("{}",json!({"event":"clock_exchange","seq":seq,"t1":t1,"t2":t2,"t3":t3,"clock_requests":requests,"clock_responses":responses}));},
            Ok(12) if &b[..4]==b"OSQ3"=>{
                let token=get(&b,4);
                if origin.is_none(){origin=Some(now()?+3_000_000_000);nonce=token;}
                if token!=nonce{invalid+=1;println!("{}",json!({"event":"nonce_mismatch"}));continue;}
                b[..4].copy_from_slice(b"OSS3");put(&mut b,12,origin.unwrap());put(&mut b,20,seconds*RATE);
                put(&mut b,28,us);put(&mut b,36,lead);put(&mut b,44,1);s.send(&b[..52])?;offers+=1;println!("{}",json!({"event":"session_offer","session_offers":offers,"clock_requests":requests,"clock_responses":responses}));
            },
            Ok(12) if &b[..4]==b"OSA3" && origin.is_some() && get(&b,4)==nonce=>{
                ready+=1;println!("{}",json!({"event":"ready_ack","ready":ready}));
                if now()?+100_000_000>=origin.unwrap(){return Err("ready acknowledgement too late".into());}
                break;
            },
            Ok(_)=>{invalid+=1;},
            Err(e) if matches!(e.kind(),io::ErrorKind::WouldBlock|io::ErrorKind::TimedOut|io::ErrorKind::Interrupted)=>{},
            Err(e)=>{println!("{}",json!({"event":"socket_error","error":e.to_string(),"clock_requests":requests,"clock_responses":responses}));return Err(e.into());}
        }
    }
    println!("{}",json!({"event":"streaming","clock_requests":requests,"clock_responses":responses,"session_offers":offers,"ready":ready}));
    let origin=origin.unwrap();let step=(RATE*us/1_000_000) as usize;
    let timeline=Timeline::new(origin,0);let mut p=vec![0;12+step*4];let mut max=0;
    for f in (0..seconds*RATE).step_by(step){
        let due=timeline.deadline_ns(f+step as u64).ok_or("deadline overflow")?;
        wait(due)?;packet(&mut p,f,step);s.send(&p)?;max=max.max(now()?.saturating_sub(due));
        if f>0 && f%RATE==0 {println!("{}",json!({"event":"stream_progress","sent_packets":f/step as u64+1,"total_packets":seconds*RATE/step as u64}));}
    }
    println!("{}",json!({"event":"complete","mode":"send","clock_requests":requests,"clock_responses":responses,"session_offers":offers,"ready":ready,"invalid":invalid,"sent_packets":seconds*RATE/step as u64,"max_sender_slip_ms":max as f64/1e6,"master_origin_ns":origin}));
    Ok(())
}
fn client(s:UdpSocket)->Result<(),Box<dyn std::error::Error>>{
    let mut b=[0u8;2048];let mut est=Estimator::default();s.set_read_timeout(Some(Duration::from_millis(100)))?;
    for seq in 0..32u64{
        let t1=now()?;b[..4].copy_from_slice(b"OSC1");put(&mut b,4,seq);put(&mut b,12,t1);s.send(&b[..20])?;
        match s.recv(&mut b){
            Ok(36) if &b[..4]==b"OSC1"&&get(&b,4)==seq&&get(&b,12)==t1=>{
                est.observe(Exchange{local_send_ns:t1,master_receive_ns:get(&b,20),master_send_ns:get(&b,28),local_receive_ns:now()?});
            },
            Ok(_)=>{},
            Err(e) if matches!(e.kind(),io::ErrorKind::WouldBlock|io::ErrorKind::TimedOut|io::ErrorKind::Interrupted)=>{},
            Err(e)=>return Err(e.into())
        }
        std::thread::sleep(Duration::from_millis(250));
    }
    let mapping=est.estimate().ok_or("clock estimation failed")?;
    let nonce=now()?;let mut session=None;
    for _ in 0..5{
        b[..4].copy_from_slice(b"OSQ3");put(&mut b,4,nonce);s.send(&b[..12])?;
        match s.recv(&mut b){
            Ok(52) if &b[..4]==b"OSS3"&&get(&b,4)==nonce=>{
                let id=u32::try_from(get(&b,44))?;
                session=Some(Session{master_origin_ns:get(&b,12),total_frames:get(&b,20),packet_us:get(&b,28),lead_ms:get(&b,36),ssrc:id});break;
            },
            Ok(_)=>{},
            Err(e) if matches!(e.kind(),io::ErrorKind::WouldBlock|io::ErrorKind::TimedOut|io::ErrorKind::Interrupted)=>{},
            Err(e)=>return Err(e.into())
        }
    }
    let cfg=session.ok_or("no session offer")?;
    let mut rx=Receiver::new(cfg,mapping,now()?)?;
    let expected=reference(cfg.total_frames);
    if now()?+100_000_000>=mapping.local_ns(cfg.master_origin_ns).ok_or("origin overflow")?{return Err("preparation too slow".into());}
    b[..4].copy_from_slice(b"OSA3");put(&mut b,4,nonce);s.send(&b[..12])?;
    s.set_nonblocking(true)?;
    let mut out=vec![0;rx.packet_bytes()];let mut h=Sha256::new();let mut max=0u64;
    let mut poll=libc::pollfd{fd:std::os::fd::AsRawFd::as_raw_fd(&s),events:libc::POLLIN,revents:0};
    while let Some(due)=rx.next_deadline(){
        let n=now()?;
        if n>=due{
            max=max.max(n-due);
            match rx.take(n,&mut out).map_err(|_|"playout error")?{
                Some(Playout::Audio|Playout::Silence)=>h.update(&out),_=>return Err("unexpected playout state".into())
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
    println!("{}",serde_json::to_string_pretty(&json!({"mode":"receive","qualified":qualified,"pcm_match":actual==expected,"sha256":actual,"expected_sha256":expected,
    "frames":rx.next_frame(),"played":stats.played,"concealed":stats.concealed,"invalid":stats.invalid,"overflow":stats.too_far,"late":stats.late+rx.deadline_rejected(),
    "max_playout_scheduler_slip_ms":max as f64/1e6,"mapping":{"offset_ns":mapping.offset_ns,"drift_ppm":mapping.drift_ppm,"samples":mapping.samples,"uncertainty_ns":mapping.estimated_uncertainty_ns},
    "scope":"frozen clock mapping; synthetic hash sink; ppoll scheduler; no DAC playback"}))?);
    Ok(())
}
fn main()->Result<(),Box<dyn std::error::Error>>{
    let a:Vec<_>=env::args().collect();
    if a.len()!=4&&a.len()!=7{return Err("server BIND PEER SECONDS PACKET_US LEAD_MS | client BIND PEER".into());}
    let bind:SocketAddr=a[2].parse()?;let peer:SocketAddr=a[3].parse()?;
    for addr in [bind,peer]{if !matches!(addr.ip(),std::net::IpAddr::V4(v) if v.is_private()||v.is_loopback())||addr.port()<1024{return Err("private IPv4 and explicit ports required".into());}}
    let s=UdpSocket::bind(bind)?;s.connect(peer)?;
    match a[1].as_str(){
        "server" if a.len()==7=>{
            let seconds:u64=a[4].parse()?;let us:u64=a[5].parse()?;let lead:u64=a[6].parse()?;
            if ![10,60,300].contains(&seconds)||!(Session{master_origin_ns:0,total_frames:seconds*RATE,packet_us:us,lead_ms:lead,ssrc:1}).step().is_some(){return Err("invalid session".into());}
            server(s,seconds,us,lead)
        },
        "client" if a.len()==4=>client(s),
        _=>Err("invalid mode".into())
    }
}
