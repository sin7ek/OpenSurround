use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{env, fs, io, net::UdpSocket, thread, time::{Duration, Instant, SystemTime, UNIX_EPOCH}};

const RATE: u64 = 48000;
const PACKETS: [u64; 5] = [1000,2500,3000,5000,7500];
const LEADS: [u64; 11] = [5,10,15,20,30,40,50,75,100,150,200];

fn sample(frame: u64, channel: usize) -> i16 {
    (((frame*(17+channel as u64*6)+channel as u64*997)%4093) as i32-2046) as i16
}
fn packet(buf: &mut [u8], frame: u64, step: u64, endpoint: usize) {
    buf[0]=0x80; buf[1]=96;
    buf[2..4].copy_from_slice(&((frame/step) as u16).to_be_bytes());
    buf[4..8].copy_from_slice(&(frame as u32).to_be_bytes());
    buf[8..12].copy_from_slice(&((endpoint+1) as u32).to_be_bytes());
    for i in 0..step as usize {
        for c in 0..2 {
            let at=12+i*4+c*2;
            buf[at..at+2].copy_from_slice(&sample(frame+i as u64,endpoint*2+c).to_be_bytes());
        }
    }
}
fn expected(total: u64, endpoint: usize) -> String {
    let mut hash=Sha256::new();
    let mut buf=[0u8;3840];
    for start in (0..total).step_by(960) {
        let n=(total-start).min(960) as usize;
        for i in 0..n {
            for c in 0..2 {
                let at=i*4+c*2;
                buf[at..at+2].copy_from_slice(&sample(start+i as u64,endpoint*2+c).to_le_bytes());
            }
        }
        hash.update(&buf[..n*4]);
    }
    format!("{:x}",hash.finalize())
}
fn cpu_seconds() -> f64 {
    let mut t=libc::timespec{tv_sec:0,tv_nsec:0};
    let rc=unsafe {libc::clock_gettime(libc::CLOCK_PROCESS_CPUTIME_ID,&mut t)};
    if rc!=0 { return 0.0; }
    t.tv_sec as f64+t.tv_nsec as f64/1e9
}
fn peak_rss() -> Option<u64> {
    let mut r: libc::rusage=unsafe {std::mem::zeroed()};
    if unsafe {libc::getrusage(libc::RUSAGE_SELF,&mut r)}==0 {
        Some(r.ru_maxrss as u64*1024)
    } else {None}
}
fn wall() -> f64 {SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs_f64()}
fn receiver(socket: UdpSocket, origin: Instant, total: u64, step: u64, lead: u64, endpoint: usize, done: std::sync::Arc<std::sync::atomic::AtomicBool>) -> io::Result<Value> {
    use std::sync::atomic::Ordering;
    socket.set_read_timeout(Some(Duration::from_millis(100)))?;
    let mut buf=[0u8;2048];
    let mut pcm=[0u8;1460];
    let mut hash=Sha256::new();
    let(mut next,mut frames,mut packets,mut missing,mut errors,mut late)=(0u64,0u64,0u64,0u64,0u64,0u64);
    let(mut min,mut max)=(f64::INFINITY,f64::NEG_INFINITY);
    loop {
        let n=match socket.recv(&mut buf) {
            Ok(n)=>n,
            Err(e) if matches!(e.kind(),io::ErrorKind::WouldBlock|io::ErrorKind::TimedOut)=>{
                if done.load(Ordering::Acquire) {break;} else {continue;}
            },
            Err(e)=>return Err(e)
        };
        let now=Instant::now();
        if n!=12+step as usize*4 || buf[0]!=0x80 || buf[1]!=96 {errors+=1;continue;}
        let seq=u16::from_be_bytes(buf[2..4].try_into().unwrap());
        let frame=u32::from_be_bytes(buf[4..8].try_into().unwrap()) as u64;
        let ssrc=u32::from_be_bytes(buf[8..12].try_into().unwrap());
        if ssrc!=(endpoint+1) as u32 || frame%step!=0 || frame>=total || frame<next || seq!=(frame/step) as u16 {errors+=1;continue;}
        missing+=(frame-next)/step; next=frame+step;
        let deadline=origin+Duration::from_nanos(frame*1_000_000_000/RATE)+Duration::from_millis(lead);
        let reserve=if now<=deadline {(deadline-now).as_secs_f64()*1000.0} else {-(now-deadline).as_secs_f64()*1000.0};
        min=min.min(reserve);max=max.max(reserve);late+=u64::from(reserve<0.0);
        for (i,pair) in buf[12..n].chunks_exact(2).enumerate() {pcm[i*2]=pair[1];pcm[i*2+1]=pair[0];}
        hash.update(&pcm[..n-12]);frames+=step;packets+=1;
        if next==total {break;}
    }
    missing+=(total-next)/step;
    let actual=format!("{:x}",hash.finalize());
    Ok(json!({"frames":frames,"packets":packets,"missing_packets":missing,"invalid_or_reordered":errors,"late_packets":late,
        "min_arrival_reserve_ms":min.is_finite().then_some(min),"max_arrival_reserve_ms":max.is_finite().then_some(max),"sha256":actual}))
}
fn run(seconds:u64,endpoints:usize,packet_us:u64,lead:u64)->Result<Value,Box<dyn std::error::Error>> {
    use std::sync::{Arc,atomic::{AtomicBool,Ordering}};
    let total=seconds*RATE;let step=RATE*packet_us/1_000_000;
    if total%step!=0 {return Err("Source requires whole RTP packets".into());}
    let started=wall();
    let hashes:Vec<_>=(0..endpoints).map(|i|expected(total,i)).collect();
    let cpu=cpu_seconds();
    let mut sockets=Vec::new();let mut senders=Vec::new();
    for _ in 0..endpoints {
        let rx=UdpSocket::bind("127.0.0.1:0")?;
        let tx=UdpSocket::bind("127.0.0.1:0")?;
        tx.connect(rx.local_addr()?)?;
        sockets.push(rx);senders.push(tx);
    }
    let origin=Instant::now()+Duration::from_millis(50);
    let done=Arc::new(AtomicBool::new(false));
    let handles:Vec<_>=sockets.into_iter().enumerate().map(|(i,s)|{
        let d=done.clone();
        thread::spawn(move ||receiver(s,origin,total,step,lead,i,d))
    }).collect();
    let mut buf=vec![0u8;12+step as usize*4];
    let(mut sum,mut max)=(0.0f64,0.0f64);
    let send_result=(||->io::Result<()>{
        for frame in (0..total).step_by(step as usize) {
            let due=origin+Duration::from_nanos((frame+step)*1_000_000_000/RATE);
            let now=Instant::now();if due>now {thread::sleep(due-now);}
            let start=Instant::now();
            for (i,tx) in senders.iter().enumerate() {
                packet(&mut buf,frame,step,i);
                tx.send(&buf)?;
            }
            let ms=start.elapsed().as_secs_f64()*1000.0;
            sum+=ms;max=max.max(ms);
        }
        Ok(())
    })();
    thread::sleep(Duration::from_millis(lead.max(100)));
    done.store(true,Ordering::Release);
    let mut rows=Vec::new();
    for (h,expected) in handles.into_iter().zip(hashes) {
        let mut r=h.join().map_err(|_|"Receiver thread panicked")??;
        r["pcm_match"]=json!(r["sha256"].as_str()==Some(expected.as_str()) && r["frames"].as_u64()==Some(total));
        r["expected_sha256"]=json!(expected);
        rows.push(r);
    }
    send_result?;
    let elapsed=origin.elapsed().as_secs_f64();
    let qualified=rows.iter().all(|r|r["pcm_match"]==true && ["missing_packets","invalid_or_reordered","late_packets"].iter().all(|k|r[*k].as_u64()==Some(0)));
    Ok(json!({"transport":"rtp_l16","implementation":"rust","qualified":qualified,"state":if qualified {"completed"} else {"failed"},
        "source_seconds":seconds,"channels":endpoints*2,"packet_us":packet_us,"scheduled_capture_to_play_ms":lead,
        "endpoints":rows,"packets_per_endpoint":total/step,"mean_dispatch_ms":sum/(total/step) as f64,"max_dispatch_ms":max,
        "elapsed_s":elapsed,"process_cpu_s":cpu_seconds()-cpu,"process_peak_rss_bytes":peak_rss(),
        "memory_scope":"Linux process lifetime high-water RSS; separate process per case",
        "started":started,"finished":wall(),"scope":"UDP localhost, shared monotonic clock, arrival deadline only; no playback, jitter buffer, clock sync, encryption or RTCP"}))
}
fn main()->Result<(),Box<dyn std::error::Error>> {
    let(mut seconds,mut endpoints,mut packet_us,mut lead)=(60u64,4usize,5000u64,20u64);
    let mut output=None;
    let mut args=env::args().skip(1);
    while let Some(arg)=args.next() {
        let value=args.next().ok_or("Missing option value")?;
        match arg.as_str() {
            "--seconds"=>seconds=value.parse()?, "--endpoints"=>endpoints=value.parse()?,
            "--packet-us"=>packet_us=value.parse()?, "--lead-ms"=>lead=value.parse()?,
            "--output"=>output=Some(value), _=>return Err(format!("Unknown option {arg}").into())
        }
    }
    if ![10,60,300].contains(&seconds)||!(1..=6).contains(&endpoints)||!PACKETS.contains(&packet_us)||!LEADS.contains(&lead) {return Err("Unsupported isolated experiment".into());}
    let row=run(seconds,endpoints,packet_us,lead)?;
    let result=json!({"transport":"rtp_l16","implementation":"rust","qualified":row["qualified"],"runs":[row]});
    let data=serde_json::to_string_pretty(&result)?;
    if let Some(path)=output {fs::write(path,format!("{data}\n"))?;}
    println!("{data}");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test] fn reference_hashes(){
        assert_eq!(expected(60*RATE,0),"e073e450743a54b38fa3a3671ae74d528b146cb7c5cfc02d47f2fa6d2abdd137");
        assert_eq!(expected(60*RATE,3),"bcd4cce12f95a10132456f5c68466e1f1fb50dcc56b42f82913dea88d5a334af");
    }
    #[test] fn packet_header_and_endian(){
        let mut buf=[0;204];
        packet(&mut buf,48*65536,48,2);
        assert_eq!(&buf[..4],&[0x80,96,0,0]);
        assert_eq!(&buf[8..12],&3u32.to_be_bytes());
        assert_eq!(&buf[12..14],&sample(48*65536,4).to_be_bytes());
    }
}
