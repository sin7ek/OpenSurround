use opensurround_bench::{JitterBuffer, Insert, Playout};

fn packet(frame:u32, step:usize)->Vec<u8> {
    let mut b=vec![0;12+step*4];
    b[0]=0x80;b[1]=96;
    b[2..4].copy_from_slice(&((frame/step as u32) as u16).to_be_bytes());
    b[4..8].copy_from_slice(&frame.to_be_bytes());
    b[8..12].copy_from_slice(&1u32.to_be_bytes());
    for (i,p) in b[12..].chunks_exact_mut(2).enumerate() {
        p.copy_from_slice(&((frame as usize+i) as u16).to_be_bytes());
    }
    b
}

#[test]
fn playout_keeps_sample_alignment_under_loss() {
    let step=240;
    let mut j=JitterBuffer::new(step,step as u64*4,1,4).unwrap();
    let mut out=vec![0;step*4];
    assert_eq!(j.insert(&packet(480,step)),Insert::Accepted);
    assert_eq!(j.insert(&packet(0,step)),Insert::Reordered);
    assert_eq!(j.insert(&packet(720,step)),Insert::Accepted);
    for f in [0u64,240,480,720] {
        assert_eq!(j.next_frame(),f);
        let result=j.take_due(&mut out).unwrap();
        if f==240 {
            assert_eq!(result,Playout::Silence);
            assert!(out.iter().all(|v|*v==0));
        } else {
            assert_eq!(result,Playout::Audio);
            assert_eq!(&out[..2],&(f as u16).to_le_bytes());
        }
    }
    assert_eq!(j.take_due(&mut out),Ok(Playout::Finished));
    assert_eq!(j.stats().played,3);
    assert_eq!(j.stats().concealed,1);
}

#[test]
fn wrong_output_length_does_not_advance(){
    let mut j=JitterBuffer::new(240,480,1,2).unwrap();
    assert!(j.take_due(&mut [0;4]).is_err());
    assert_eq!(j.next_frame(),0);
}
