//! Experimental unicast clock exchange on a trusted isolated network.
use opensurround_bench::clock::{Estimator,Exchange};
use std::{env,io,net::{UdpSocket,SocketAddr},time::{Duration,Instant}};
use serde_json::json;

const MAGIC:&[u8;4]=b"OSC1";
fn now_ns()->io::Result<u64>{
    let mut ts=libc::timespec{tv_sec:0,tv_nsec:0};
    if unsafe{libc::clock_gettime(libc::CLOCK_MONOTONIC,&mut ts)}!=0{return Err(io::Error::last_os_error());}
    Ok(ts.tv_sec as u64*1_000_000_000+ts.tv_nsec as u64)
}
fn get(b:&[u8],at:usize)->u64{u64::from_be_bytes(b[at..at+8].try_into().unwrap())}
fn put(b:&mut [u8],at:usize,v:u64){b[at..at+8].copy_from_slice(&v.to_be_bytes());}
fn private(a:SocketAddr)->bool{match a.ip(){std::net::IpAddr::V4(v)=>v.is_private()||v.is_loopback(),_=>false}}
fn main()->Result<(),Box<dyn std::error::Error>>{
    let args:Vec<_>=env::args().collect();
    if args.len()!=4{return Err("Usage: clock_lab server|client IPv4:port seconds (1–300)".into());}
    let addr:SocketAddr=args[2].parse()?;
    let seconds:u64=args[3].parse()?;
    if !private(addr)||addr.port()<1024||!(1..=300).contains(&seconds){return Err("Use private IPv4 and bounded duration".into());}
    let end=Instant::now()+Duration::from_secs(seconds);
    if args[1]=="server"{
        let s=UdpSocket::bind(addr)?;
        s.set_read_timeout(Some(Duration::from_millis(100)))?;
        let mut b=[0u8;128];
        let mut served=0u64;
        while Instant::now()<end{
            match s.recv_from(&mut b){
                Ok((20,peer)) if private(peer)&&&b[..4]==MAGIC=>{
                    let t2=now_ns()?;
                    put(&mut b,20,t2);put(&mut b,28,now_ns()?);
                    s.send_to(&b[..36],peer)?;served+=1;
                },
                Ok(_)=>{},
                Err(e) if matches!(e.kind(),io::ErrorKind::WouldBlock|io::ErrorKind::TimedOut)=>{},
                Err(e)=>return Err(e.into())
            }
        }
        println!("{}",json!({"served":served,"scope":"experimental unauthenticated clock server"}));
    }else if args[1]=="client"{
        let s=UdpSocket::bind("0.0.0.0:0")?;s.connect(addr)?;
        s.set_read_timeout(Some(Duration::from_millis(100)))?;
        let mut e=Estimator::default();
        let(mut sent,mut accepted)=(0u64,0u64);
        let mut b=[0u8;128];
        while Instant::now()<end{
            let t1=now_ns()?;
            b[..4].copy_from_slice(MAGIC);put(&mut b,4,sent);put(&mut b,12,t1);
            s.send(&b[..20])?;sent+=1;
            match s.recv(&mut b){
                Ok(36)=>{
                    let t4=now_ns()?;
                    if &b[..4]==MAGIC&&get(&b,4)==sent-1&&get(&b,12)==t1 {
                        accepted+=u64::from(e.observe(Exchange{local_send_ns:t1,master_receive_ns:get(&b,20),master_send_ns:get(&b,28),local_receive_ns:t4}));
                    }
                },
                Ok(_)=>{},
                Err(err) if matches!(err.kind(),io::ErrorKind::WouldBlock|io::ErrorKind::TimedOut)=>{},
                Err(err)=>return Err(err.into())
            }
            std::thread::sleep(Duration::from_millis(250));
        }
        let mapping=e.estimate().map(|m|json!({"anchor_master_ns":m.anchor_master_ns,"local_minus_master_ns":m.offset_ns,"drift_ppm":m.drift_ppm,"min_rtt_ns":m.min_rtt_ns,"samples":m.samples,"estimated_uncertainty_ns":m.estimated_uncertainty_ns}));
        println!("{}",serde_json::to_string_pretty(&json!({"sent":sent,"accepted":accepted,"mapping":mapping,"scope":"Clock diagnostics only; no audio scheduling or guaranteed error bound"}))?);
    }else{return Err("Unknown mode".into());}
    Ok(())
}
