use crc32c::crc32c;
use serde::{Deserialize, Serialize};
use std::{
    env,
    fs::{self, OpenOptions},
    io::{self, Read},
    os::{
        fd::AsRawFd,
        unix::fs::{FileExt, OpenOptionsExt},
    },
    time::Instant,
};

const LIMIT: usize = 8 << 20;

#[derive(Serialize, Deserialize, PartialEq)]
struct Write {
    subject: String,
    payload: String,
}
#[derive(Serialize, Deserialize)]
struct Record {
    sequence: u64,
    subject: String,
    payload: String,
}
#[derive(Default, Serialize, Deserialize)]
#[serde(default)]
struct Vote {
    quorum: bool,
    tip: u32,
    group: String,
    epoch: String,
    id: u64,
    promised: u64,
    accepted: u64,
    slot: u64,
    value: Vec<Write>,
    suffix: Vec<Record>,
    base: u64,
}
#[derive(Serialize, Deserialize)]
struct Delta {
    promised: u64,
    through: u64,
    tip: u32,
    #[serde(default)]
    accept: Vec<Write>,
    #[serde(default)]
    learn: Vec<Write>,
}

fn persist(path: &str, i: usize, batch: Vec<Write>) -> io::Result<()> {
    let f = OpenOptions::new()
        .read(true)
        .write(true)
        .custom_flags(libc::O_NOFOLLOW)
        .open(path)?;
    let off = f.metadata()?.len();
    assert!(off > 0 && off <= LIMIT as u64 && i < 256);
    let body = serde_json::to_vec(&Delta {
        promised: 3,
        through: i as u64,
        tip: i as u32 + 1,
        accept: batch,
        learn: vec![],
    })?;
    assert!(body.len() + 28 <= LIMIT - off as usize);
    let mut frame = Vec::with_capacity(body.len() + 28);
    frame.extend(b"R3D3");
    frame.extend(off.to_le_bytes());
    frame.extend((body.len() as u64).to_le_bytes());
    frame.extend(crc32c(&body).to_le_bytes());
    frame.extend(crc32c(&frame).to_le_bytes());
    frame.extend(body);
    f.write_all_at(&frame, off)?;
    // SAFETY: f owns the live descriptor. F_FULLFSYNC needs no pointer.
    if unsafe { libc::fcntl(f.as_raw_fd(), libc::F_FULLFSYNC, 0) } == -1 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

#[cfg(not(feature = "decode"))]
use serde_json::from_slice;
#[cfg(not(feature = "encode"))]
use serde_json::to_string;
#[cfg(feature = "decode")]
use sonic_rs::from_slice;
#[cfg(feature = "encode")]
use sonic_rs::to_string;

#[derive(Default)]
struct Phases {
    read: u128,
    frame: u128,
    decode: u128,
    apply: u128,
    encode: u128,
}

fn start() -> Option<Instant> {
    cfg!(feature = "profile").then(Instant::now)
}

fn charge(total: &mut u128, t: Option<Instant>) {
    if let Some(t) = t {
        *total += t.elapsed().as_nanos();
    }
}

fn batch_json(batch: &[Write], phases: &mut Phases) -> String {
    let t = start();
    let encoded = to_string(batch).unwrap();
    charge(&mut phases.encode, t);
    encoded
}

impl Vote {
    fn advance(&mut self, d: Delta, phases: &mut Phases) {
        let prior = self.base + self.suffix.len() as u64;
        assert!(d.promised >= self.promised && d.promised != 0 && d.through >= prior);
        let mut certified = d.through;
        if !d.learn.is_empty() {
            assert!(d.accept.is_empty() && certified > prior);
            certified -= 1;
        }
        if certified > prior {
            assert!(
                certified == prior + 1
                    && self.slot == certified
                    && self.accepted != 0
                    && self.accepted == self.promised
                    && !self.value.is_empty()
            );
            self.suffix.push(Record {
                sequence: certified,
                subject: "r3.batch".into(),
                payload: batch_json(&self.value, phases),
            });
        }
        if !d.learn.is_empty() {
            self.suffix.push(Record {
                sequence: d.through,
                subject: "r3.batch".into(),
                payload: batch_json(&d.learn, phases),
            });
        }
        if d.through > prior {
            self.slot = 0;
            self.accepted = 0;
            self.value.clear();
        }
        self.promised = d.promised;
        if !d.accept.is_empty() {
            assert!(
                self.accepted != self.promised
                    || batch_json(&self.value, phases) == batch_json(&d.accept, phases)
            );
            self.slot = d.through + 1;
            self.accepted = self.promised;
            self.value = d.accept;
        }
    }
}

fn replay(path: &str, phases: &mut Phases) -> io::Result<(Vote, u32)> {
    let t = start();
    let mut f = OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)?;
    let info = f.metadata()?;
    assert!(info.is_file() && info.len() <= LIMIT as u64);
    let mut data = vec![0; info.len() as usize];
    f.read_exact(&mut data)?;
    charge(&mut phases.read, t);
    let mut vote: Option<Vote> = None;
    let mut tip = 0;
    let mut at = 0;
    let mut count = 0;
    while data.len() - at >= 28 {
        let t = start();
        let h = &data[at..at + 28];
        let magic = if at == 0 { b"R3V3" } else { b"R3D3" };
        assert!(
            crc32c(&h[..24]).to_le_bytes() == h[24..]
                && &h[..4] == magic
                && (at as u64).to_le_bytes() == h[4..12]
        );
        let size = u64::from_le_bytes(h[12..20].try_into().unwrap());
        assert!(size > 0 && size <= (LIMIT - at - 28) as u64);
        let end = at + 28 + size as usize;
        if end > data.len() {
            break;
        }
        let body = &data[at + 28..end];
        assert!(crc32c(body).to_le_bytes() == h[20..24]);
        charge(&mut phases.frame, t);
        let t = start();
        if let Some(v) = &mut vote {
            count += 1;
            assert!(count <= 256);
            let d: Delta = from_slice(body).unwrap();
            charge(&mut phases.decode, t);
            let t = start();
            tip = d.tip;
            v.advance(d, phases);
            charge(&mut phases.apply, t);
        } else {
            let v: Vote = from_slice(body).unwrap();
            charge(&mut phases.decode, t);
            let t = start();
            assert!(v.accepted <= v.promised);
            tip = v.tip;
            vote = Some(v);
            charge(&mut phases.apply, t);
        }
        at = end;
    }
    Ok((vote.expect("missing snapshot"), tip))
}

fn main() -> io::Result<()> {
    let args: Vec<_> = env::args().collect();
    let path = format!("{}/r3.json", args[2]);
    let mut times = vec![];
    let begin;
    let mut phases = Phases::default();
    if args[1] == "append" {
        let batches: Vec<Vec<Write>> =
            serde_json::from_slice(&fs::read(format!("{}/input", args[2]))?)?;
        begin = Instant::now();
        for (i, b) in batches.into_iter().enumerate() {
            let start = Instant::now();
            persist(&path, i, b)?;
            times.push(start.elapsed().as_nanos());
        }
    } else {
        let runs = args[3].parse::<usize>().unwrap();
        begin = Instant::now();
        for _ in 0..runs {
            let start = Instant::now();
            let (v, tip) = replay(&path, &mut phases)?;
            times.push(start.elapsed().as_nanos());
            if args[1] == "verify" {
                println!("{}\n{tip}", serde_json::to_string(&v)?);
                return Ok(());
            }
        }
    }
    println!("{}", begin.elapsed().as_nanos());
    println!("{}", serde_json::to_string(&times)?);
    if cfg!(feature = "profile") {
        println!(
            "{} {} {} {} {}",
            phases.read,
            phases.frame,
            phases.decode,
            phases.apply - phases.encode,
            phases.encode
        );
    }
    Ok(())
}
