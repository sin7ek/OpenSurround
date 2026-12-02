//! Offline event simulation: exact deadlines, no real-time scheduling or physical output.
use opensurround_bench::{JitterBuffer,Playout,Timeline,RATE};
use serde_json::json;
use sha2::{Digest,Sha256};
use std::{env,fs};
fn sample(f:u64,c:usize)->i16{(((f*(17+c as u64*6)+c as u64*997)%4093) as i32-2046) as i16}
fn packet(f:u64,step:usize)->Vec<u8>{
    let mut b=vec![0;12+step*4];b[0]=128;b[1]=96;
    b[2..4].copy_from_slice(&((f/step as u64) as u16).to_be_bytes());
    b[4..8].copy_from_slice(&(f as u32).to_be_bytes());
    b[8..12].copy_from_slice(&1u32.to_be_bytes());
    for i in 0..step{for c in 0..2{
        let at=12+i*4+c*2;b[at..at+2].copy_from_slice(&sample(f+i as u64,c).to_be_bytes());
    }}b
}
fn main()->Result<(),Box<dyn std::error::Error>>{
    let(mut seconds,mut us,mut lead,mut delay,mut loss_every,mut spike_every,mut spike_ms)=(60u64,5000u64,20u64,2u64,0u64,0u64,0u64);
    let mut output=None;
    let mut args=env::args().skip(1);
    while let Some(k)=args.next(){
        let v=args.next().ok_or("Missing option value")?;
        match k.as_str(){
            "--seconds"=>seconds=v.parse()?, "--packet-us"=>us=v.parse()?, "--lead-ms"=>lead=v.parse()?,
            "--delay-ms"=>delay=v.parse()?, "--loss-every"=>loss_every=v.parse()?,
            "--spike-every"=>spike_every=v.parse()?, "--spike-ms"=>spike_ms=v.parse()?,
            "--output"=>output=Some(v),_=>return Err(format!("Unknown option {k}").into())
        }
    }
    if ![10,60,300].contains(&seconds)||![1000,2500,3000,5000,7500].contains(&us)
        || !(1..=200).contains(&lead)||delay>1000||spike_ms>1000{return Err("Invalid experiment".into());}
    let total=RATE*seconds;let step=(RATE*us/1_000_000) as usize;
    if total%step as u64!=0{return Err("Whole packets required".into());}
    let count=total/step as u64;
    let timeline=Timeline::new(0,lead*1_000_000);
    let mut events=Vec::with_capacity(count as usize);
    let mut injected_loss=0;
    for i in 0..count{
        if loss_every>0 && (i+1)%loss_every==0 {injected_loss+=1;continue;}
        let extra=if spike_every>0&&(i+1)%spike_every==0{spike_ms}else{0};
        events.push(((i+1)*us*1000+(delay+extra)*1_000_000,i));
    }
    events.sort_unstable();
    let capacity=((lead*1000+us-1)/us+4) as usize;
    let mut j=JitterBuffer::new(step,total,1,capacity)?;
    let mut out=vec![0;step*4];
    let mut hash=Sha256::new();let mut reference=Sha256::new();
    let mut pos=0;let mut expected_concealed=0u64;
    for i in 0..count{
        let frame=i*step as u64;
        let deadline=timeline.deadline_ns(frame).ok_or("Deadline overflow")?;
        while pos<events.len()&&events[pos].0<=deadline{
            j.insert(&packet(events[pos].1*step as u64,step));pos+=1;
        }
        let extra=if spike_every>0&&(i+1)%spike_every==0{spike_ms}else{0};
        let expected_missing=(loss_every>0&&(i+1)%loss_every==0)||
            (i+1)*us*1000+(delay+extra)*1_000_000>deadline;
        expected_concealed+=u64::from(expected_missing);
        let played=j.take_due(&mut out).map_err(|_|"Invalid playout buffer")?;
        if played==Playout::Finished{return Err("Premature end".into());}
        hash.update(&out);
        let mut expected=packet(frame,step);
        if expected_missing{expected[12..].fill(0);}else{for p in expected[12..].chunks_exact_mut(2){p.swap(0,1);}}
        reference.update(&expected[12..]);
    }
    while pos<events.len(){j.insert(&packet(events[pos].1*step as u64,step));pos+=1;}
    let s=j.stats();let actual=format!("{:x}",hash.finalize());let expected=format!("{:x}",reference.finalize());
    let experiment_passed=actual==expected&&s.concealed==expected_concealed&&s.invalid==0&&s.too_far==0&&j.next_frame()==total;
    let audio_qualified=experiment_passed&&s.concealed==0;
    let result=json!({"implementation":"rust","transport":"rtp_l16","mode":"virtual_playout",
        "scope":"Offline deterministic event simulation, not real-time audio or measured network latency",
        "experiment_passed":experiment_passed,"qualified":audio_qualified,"source_seconds":seconds,"packet_us":us,"lead_ms":lead,
        "delay_ms":delay,"loss_every":loss_every,"spike_every":spike_every,"spike_ms":spike_ms,
        "injected_loss":injected_loss,"expected_concealed_packets":expected_concealed,"concealed_packets":s.concealed,
        "played_packets":s.played,"late_packets":s.late,"reordered_packets":s.reordered,"duplicate_packets":s.duplicates,
        "invalid_packets":s.invalid,"overflow_packets":s.too_far,"buffer_high_water_packets":s.high_water,"buffer_capacity_packets":capacity,
        "frames":j.next_frame(),"sha256":actual,"expected_fault_adjusted_sha256":expected,"pcm_match_fault_adjusted":actual==expected});
    let data=serde_json::to_string_pretty(&result)?;
    if let Some(p)=output{fs::write(p,format!("{data}\n"))?;}println!("{data}");
    if !experiment_passed{std::process::exit(1);}Ok(())
}
