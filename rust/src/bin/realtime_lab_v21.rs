//! Experimental finite-session UDP lab. Both peers need an agreed clock origin.
//! Receiver hashes scheduled PCM, not physical audio. Use only a trusted LAN.
use opensurround_bench::{JitterBuffer,Packet,Timeline,RATE};
use serde_json::json;
use sha2::{Sha256,Digest};
use std::{env,io,net::{UdpSocket,SocketAddr},os::fd::{AsRawFd,FromRawFd,OwnedFd}};

fn now()->io::Result<u64>{
    let mut t=libc::timespec{tv_sec:0,tv_nsec:0};
    if unsafe{libc::clock_gettime(libc::CLOCK_MONOTONIC,&mut t)}!=0{return Err(io::Error::last_os_error());}
    Ok(t.tv_sec as u64*1_000_000_000+t.tv_nsec as u64)
}
fn ts(n:u64)->libc::timespec{libc::timespec{tv_sec:(n/1_000_000_000) as _,tv_nsec:(n%1_000_000_000) as _}}
fn wait_until(t:u64)->io::Result<()>{
    loop{let rc=unsafe{libc::clock_nanosleep(libc::CLOCK_MONOTONIC,libc::TIMER_ABSTIME,&ts(t),std::ptr::null_mut())};
        if rc==0{return Ok(());}if rc!=libc::EINTR{return Err(io::Error::from_raw_os_error(rc));}}
}
struct Wake { timer:OwnedFd, epoll:OwnedFd }
fn fd(raw:i32)->io::Result<OwnedFd>{
    if raw<0{Err(io::Error::last_os_error())}else{Ok(unsafe{OwnedFd::from_raw_fd(raw)})}
}
impl Wake{
    fn new(s:&UdpSocket)->io::Result<Self>{
        let timer=fd(unsafe{libc::timerfd_create(libc::CLOCK_MONOTONIC,libc::TFD_CLOEXEC|libc::TFD_NONBLOCK)})?;
        let epoll=fd(unsafe{libc::epoll_create1(libc::EPOLL_CLOEXEC)})?;
        for (f,id) in [(s.as_raw_fd(),1),(timer.as_raw_fd(),2)]{
            let mut event=libc::epoll_event{events:libc::EPOLLIN as u32,u64:id};
            if unsafe{libc::epoll_ctl(epoll.as_raw_fd(),libc::EPOLL_CTL_ADD,f,&mut event)}<0{return Err(io::Error::last_os_error());}
        }
        Ok(Self{timer,epoll})
    }
    fn arm(&self,due:u64)->io::Result<()>{
        let spec=libc::itimerspec{it_interval:ts(0),it_value:ts(due)};
        if unsafe{libc::timerfd_settime(self.timer.as_raw_fd(),libc::TFD_TIMER_ABSTIME,&spec,std::ptr::null_mut())}<0{return Err(io::Error::last_os_error());}
        Ok(())
    }
    fn wait(&self)->io::Result<()>{
        let mut events=[libc::epoll_event{events:0,u64:0};2];
        loop{
            let n=unsafe{libc::epoll_wait(self.epoll.as_raw_fd(),events.as_mut_ptr(),2,-1)};
            if n<0{let e=io::Error::last_os_error();if e.kind()==io::ErrorKind::Interrupted{continue;}return Err(e);}
            for event in &events[..n as usize]{
                if event.u64==2{
                    let mut count=0u64;
                    let rc=unsafe{libc::read(self.timer.as_raw_fd(),(&mut count as *mut u64).cast(),8)};
                    if rc<0{let e=io::Error::last_os_error();if !matches!(e.kind(),io::ErrorKind::WouldBlock|io::ErrorKind::Interrupted){return Err(e);}}
                }
            }
            return Ok(());
        }
    }
}
fn scheduling()->io::Result<serde_json::Value>{
    let policy=unsafe{libc::sched_getscheduler(0)};
    let mut param=libc::sched_param{sched_priority:0};
    if policy<0||unsafe{libc::sched_getparam(0,&mut param)}<0{return Err(io::Error::last_os_error());}
    let mut mask:libc::cpu_set_t=unsafe{std::mem::zeroed()};
    if unsafe{libc::sched_getaffinity(0,std::mem::size_of_val(&mask),&mut mask)}<0{return Err(io::Error::last_os_error());}
    let cpus:Vec<_>=(0..libc::CPU_SETSIZE as usize).filter(|i|unsafe{libc::CPU_ISSET(*i,&mask)}).collect();
    Ok(json!({"policy":policy,"priority":param.sched_priority,"cpus":cpus}))
}
fn normal_priority()->io::Result<()>{
    let param=libc::sched_param{sched_priority:0};
    if unsafe{libc::sched_setscheduler(0,libc::SCHED_OTHER,&param)}<0{return Err(io::Error::last_os_error());}
    Ok(())
}
fn cpu_ns()->io::Result<u64>{
    let mut t=ts(0);
    if unsafe{libc::clock_gettime(libc::CLOCK_PROCESS_CPUTIME_ID,&mut t)}!=0{return Err(io::Error::last_os_error());}
    Ok(t.tv_sec as u64*1_000_000_000+t.tv_nsec as u64)
}
fn diagnostics(v:&[u64],step:usize)->serde_json::Value{
    let mut buckets=vec![(0u64,0u64,0u64);(v.len()*step+RATE as usize-1)/RATE as usize];
    let mut worst:Vec<(usize,u64)>=v.iter().copied().enumerate().filter(|(_,n)|*n>1_000_000).collect();
    worst.sort_unstable_by_key(|(_,n)|std::cmp::Reverse(*n));
    for (i,n) in v.iter().copied().enumerate(){
        let b=&mut buckets[i*step/RATE as usize];b.0=b.0.max(n);b.1+=u64::from(n>1_000_000);b.2+=u64::from(n>5_000_000);
    }
    json!({"worst_32":worst.iter().take(32).map(|(i,n)|json!({"frame":i*step,"source_s":(*i*step) as f64/RATE as f64,"slip_ms":*n as f64/1e6})).collect::<Vec<_>>(),
        "per_second":buckets.iter().enumerate().map(|(i,(max,one,five))|json!({"second":i,"max_ms":*max as f64/1e6,"over_1ms":one,"over_5ms":five})).collect::<Vec<_>>()})
}
fn distribution(v:&mut [u64])->serde_json::Value{
    if v.is_empty(){return json!(null);}
    v.sort_unstable();
    let percentile=|p:f64|v[((p*v.len() as f64).ceil() as usize).max(1)-1] as f64/1e6;
    json!({"samples":v.len(),"mean_ms":v.iter().map(|x|*x as f64).sum::<f64>()/v.len() as f64/1e6,
        "p50_ms":percentile(0.5),"p95_ms":percentile(0.95),"p99_ms":percentile(0.99),"p999_ms":percentile(0.999),
        "max_ms":percentile(1.0),"over_0_2ms":v.iter().filter(|x|**x>200_000).count(),
        "over_1ms":v.iter().filter(|x|**x>1_000_000).count(),"over_5ms":v.iter().filter(|x|**x>5_000_000).count()})
}
fn private(a:SocketAddr)->bool{
    matches!(a.ip(),std::net::IpAddr::V4(v) if v.is_private()||v.is_loopback()) && a.port()>=1024
}
fn sample(f:u64,c:usize)->i16{(((f*(17+c as u64*6)+c as u64*997)%4093) as i32-2046) as i16}
fn encode(b:&mut [u8],f:u64,step:usize,id:u32){
    b[0]=128;b[1]=96;
    b[2..4].copy_from_slice(&((f/step as u64) as u16).to_be_bytes());
    b[4..8].copy_from_slice(&(f as u32).to_be_bytes());
    b[8..12].copy_from_slice(&id.to_be_bytes());
    for i in 0..step{for c in 0..2{
        let at=12+i*4+c*2;
        b[at..at+2].copy_from_slice(&sample(f+i as u64,(id as usize-1)*2+c).to_be_bytes());
    }}
}
fn expected(total:u64,id:u32)->String{
    let mut h=Sha256::new();let mut b=[0u8;3840];
    for f in (0..total).step_by(960){
        let n=(total-f).min(960) as usize;
        for i in 0..n{for c in 0..2{
            let at=i*4+c*2;b[at..at+2].copy_from_slice(&sample(f+i as u64,(id as usize-1)*2+c).to_le_bytes());
        }}
        h.update(&b[..n*4]);
    }format!("{:x}",h.finalize())
}
fn send(bind:SocketAddr,targets:&[SocketAddr],origin:u64,total:u64,step:usize)->Result<(),Box<dyn std::error::Error>>{
    let s=UdpSocket::bind(bind)?;
    let mut b=vec![0;12+step*4];let mut max_slip=0;let mut sent=0u64;
    let timeline=Timeline::new(origin,0);
    let sched=scheduling()?;let cpu_start=cpu_ns()?;
    let mut slips=Vec::with_capacity((total/step as u64) as usize);
    for f in (0..total).step_by(step){
        let due=timeline.deadline_ns(f+step as u64).ok_or("deadline overflow")?;
        wait_until(due)?;
        for (i,target) in targets.iter().enumerate(){
            encode(&mut b,f,step,(i+1) as u32);
            s.send_to(&b,target)?;sent+=1;
        }
        let slip=now()?.saturating_sub(due);max_slip=max_slip.max(slip);slips.push(slip);
    }
    normal_priority()?;let cpu_end=cpu_ns()?;let post=scheduling()?;
    // All supported leads are <=200 ms. Delay expensive reporting until after the nominal session end.
    let report_at=origin.checked_add(total*1_000_000_000/RATE).and_then(|n|n.checked_add(500_000_000)).ok_or("report deadline overflow")?;
    wait_until(report_at)?;let diag=diagnostics(&slips,step);
    println!("{}",json!({"scheduling":sched,"post_scheduling":post,"process_cpu_window_s":cpu_end.saturating_sub(cpu_start) as f64/1e9,"deadline_diagnostics":diag,"mode":"send","sent_packets":sent,"max_sender_slip_ms":max_slip as f64/1e6,"scheduler":"absolute_clock_nanosleep","sender_slip":distribution(&mut slips),"scope":"synthetic native UDP sender"}));
    Ok(())
}
fn receive(bind:SocketAddr,peer:SocketAddr,origin:u64,total:u64,step:usize,lead:u64,id:u32)->Result<(),Box<dyn std::error::Error>>{
    let s=UdpSocket::bind(bind)?;s.connect(peer)?;s.set_nonblocking(true)?;
    let wake=Wake::new(&s)?;
    let capacity=((lead*48+step as u64-1)/step as u64+8) as usize;
    let mut j=JitterBuffer::new(step,total,id,capacity)?;
    let timeline=Timeline::new(origin,lead*1_000_000);
    let mut buf=[0u8;2048];let mut out=vec![0;step*4];
    let mut hash=Sha256::new();let mut max_slip=0;let mut deadline_rejected=0u64;
    let mut min_reserve=i128::MAX;
    let mut slips=Vec::with_capacity((total/step as u64) as usize);
    let sched=scheduling()?;
    // Compute the reference at normal priority before the stream starts.
    let policy=unsafe{libc::sched_getscheduler(0)};
    let mut param=libc::sched_param{sched_priority:0};
    if policy<0||unsafe{libc::sched_getparam(0,&mut param)}<0{return Err(io::Error::last_os_error().into());}
    normal_priority()?;
    let expected=expected(total,id);
    if unsafe{libc::sched_setscheduler(0,policy,&param)}<0{return Err(io::Error::last_os_error().into());}
    if now()?>=origin{return Err("Reference preparation exceeded start origin".into());}
    let cpu_start=cpu_ns()?;
    let mut armed=None;
    while j.next_frame()<total{
        let due=timeline.deadline_ns(j.next_frame()).ok_or("deadline overflow")?;
        let n=now()?;
        if n>=due{
            max_slip=max_slip.max(n-due);slips.push(n-due);
            j.take_due(&mut out).map_err(|_|"playout buffer error")?;
            hash.update(&out);continue;
        }
        if armed!=Some(due){wake.arm(due)?;armed=Some(due);}
        match s.recv(&mut buf){
            Ok(len)=>{
                let received=now()?;
                if let Ok(p)=Packet::parse(&buf[..len]){
                    if let Some(deadline)=timeline.deadline_ns(p.frame as u64){
                        if p.ssrc==id && p.frames()==step && (p.frame as u64)<total &&
                           p.frame as u64%step as u64==0 && p.sequence==(p.frame as u64/step as u64) as u16 {
                            let reserve=i128::from(deadline)-i128::from(received);
                            min_reserve=min_reserve.min(reserve);
                            if reserve<0{deadline_rejected+=1;continue;}
                        }
                    }
                }
                j.insert(&buf[..len]);
            },
            Err(e) if e.kind()==io::ErrorKind::WouldBlock=>{wake.wait()?;},
            Err(e) if e.kind()==io::ErrorKind::Interrupted=>{},
            Err(e)=>return Err(e.into())
        }
    }
    normal_priority()?;let cpu_end=cpu_ns()?;let post=scheduling()?;
    let report_at=origin.checked_add(total*1_000_000_000/RATE).and_then(|n|n.checked_add(500_000_000)).ok_or("report deadline overflow")?;
    wait_until(report_at)?;let diag=diagnostics(&slips,step);
    let stats=j.stats();let actual=format!("{:x}",hash.finalize());
    let qualified=actual==expected&&stats.concealed==0&&stats.invalid==0&&stats.too_far==0&&deadline_rejected==0&&stats.late==0&&max_slip<=1_000_000;
    println!("{}",serde_json::to_string_pretty(&json!({"scheduling":sched,"post_scheduling":post,"process_cpu_window_s":cpu_end.saturating_sub(cpu_start) as f64/1e9,"deadline_diagnostics":diag,"mode":"receive","qualified":qualified,"ssrc":id,
      "frames":j.next_frame(),"sha256":actual,"expected_sha256":expected,"pcm_match":actual==expected,
      "played_packets":stats.played,"concealed_packets":stats.concealed,"reordered_packets":stats.reordered,
      "duplicate_packets":stats.duplicates,"late_packets_observed":stats.late+deadline_rejected,
      "invalid_packets":stats.invalid,"overflow_packets":stats.too_far,"buffer_high_water_packets":stats.high_water,
      "scheduler":"timerfd_epoll","playout_slip":distribution(&mut slips),"buffer_capacity_packets":capacity,"max_playout_scheduler_slip_ms":max_slip as f64/1e6,
      "min_observed_arrival_reserve_ms":(min_reserve!=i128::MAX).then_some(min_reserve as f64/1e6),
      "scope":"Userspace receive timestamp and scheduled hash sink; 1 ms scheduler-slip threshold; no physical audio; packets after final deadline not observed"}))?);
    Ok(())
}
fn main()->Result<(),Box<dyn std::error::Error>>{
    let a:Vec<_>=env::args().collect();
    if a.len()<2{return Err("Use now, send or receive".into());}
    if a[1]=="now" {println!("{}",now()?);return Ok(());}
    if a.len()<7{return Err("send BIND ORIGIN_NS SECONDS PACKET_US TARGET... (at least one); receive BIND ORIGIN_NS SECONDS PACKET_US PEER LEAD_MS SSRC".into());}
    let bind:SocketAddr=a[2].parse()?;let origin:u64=a[3].parse()?;
    let seconds:u64=a[4].parse()?;let us:u64=a[5].parse()?;
    if !private(bind)||![10,60,300].contains(&seconds)||![1000,2500,3000,5000,7500].contains(&us){return Err("Invalid configuration".into());}
    let n=now()?;
    if origin<n||origin-n>120_000_000_000{return Err("Origin must be in the next 120 seconds on this device's monotonic clock".into());}
    let total=seconds*RATE;let step=(RATE*us/1_000_000) as usize;
    if total%step as u64!=0{return Err("Whole packets required".into());}
    match a[1].as_str(){
        "send"=>{
            let targets:Vec<SocketAddr>=a[6..].iter().map(|s|s.parse()).collect::<Result<_,_>>()?;
            if targets.is_empty()||targets.len()>6||targets.iter().any(|a|!private(*a))||
                targets.iter().enumerate().any(|(i,a)|targets[..i].contains(a)){return Err("Use 1–6 distinct private targets".into());}
            send(bind,&targets,origin,total,step)
        },
        "receive" if a.len()==9=>{
            let peer:SocketAddr=a[6].parse()?;let lead:u64=a[7].parse()?;let id:u32=a[8].parse()?;
            if !private(peer)||!(1..=200).contains(&lead)||!(1..=6).contains(&id){return Err("Invalid receiver configuration".into());}
            receive(bind,peer,origin,total,step,lead,id)
        },
        _=>Err("Invalid mode or argument count".into())
    }
}
