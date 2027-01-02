mod binary;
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
#[derive(Serialize, Deserialize, PartialEq)]
#[serde(untagged)]
enum Payload {
    Json(String),
    #[serde(skip)]
    Binary(Vec<u8>),
}
#[derive(Serialize, Deserialize)]
struct Record {
    sequence: u64,
    subject: String,
    payload: Payload,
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

fn frame(magic: &[u8; 4], off: u64, body: &[u8]) -> Vec<u8> {
    let mut frame = Vec::with_capacity(body.len() + 28);
    frame.extend(magic);
    frame.extend(off.to_le_bytes());
    frame.extend((body.len() as u64).to_le_bytes());
    frame.extend(crc32c(body).to_le_bytes());
    frame.extend(crc32c(&frame).to_le_bytes());
    frame.extend_from_slice(body);
    frame
}
fn persist(packed: bool, path: &str, i: usize, batch: Vec<Write>) -> io::Result<()> {
    let f = OpenOptions::new()
        .read(true)
        .write(true)
        .custom_flags(libc::O_NOFOLLOW)
        .open(path)?;
    let off = f.metadata()?.len();
    assert!(off > 0 && off <= LIMIT as u64 && i < 256);
    let d = Delta {
        promised: 3,
        through: i as u64,
        tip: i as u32 + 1,
        accept: batch,
        learn: vec![],
    };
    let body = if packed {
        binary::delta(&d)
    } else {
        #[cfg(not(feature = "encode"))]
        use serde_json::to_vec;
        #[cfg(feature = "encode")]
        use sonic_rs::to_vec;
        to_vec(&d).unwrap()
    };
    assert!(body.len() + 28 <= LIMIT - off as usize);
    let frame = frame(if packed { b"R3DB" } else { b"R3D3" }, off, &body);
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

fn batch_payload(packed: bool, batch: &[Write], phases: &mut Phases) -> Payload {
    if packed {
        return Payload::Binary(binary::batch(batch));
    }
    let t = start();
    let encoded = to_string(batch).unwrap();
    charge(&mut phases.encode, t);
    Payload::Json(encoded)
}

impl Vote {
    fn advance(&mut self, packed: bool, d: Delta, phases: &mut Phases) {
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
                payload: batch_payload(packed, &self.value, phases),
            });
        }
        if !d.learn.is_empty() {
            self.suffix.push(Record {
                sequence: d.through,
                subject: "r3.batch".into(),
                payload: batch_payload(packed, &d.learn, phases),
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
                    || batch_payload(packed, &self.value, phases)
                        == batch_payload(packed, &d.accept, phases)
            );
            self.slot = d.through.checked_add(1).unwrap();
            self.accepted = self.promised;
            self.value = d.accept;
        }
    }
}

fn replay(packed: bool, path: &str, phases: &mut Phases) -> io::Result<(Vote, u32)> {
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
        let magic = match (packed, at == 0) {
            (true, true) => b"R3VB",
            (true, false) => b"R3DB",
            (false, true) => b"R3V3",
            _ => b"R3D3",
        };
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
            let d: Delta = if packed {
                binary::Cursor(body).delta()
            } else {
                from_slice(body).unwrap()
            };
            charge(&mut phases.decode, t);
            let t = start();
            tip = d.tip;
            v.advance(packed, d, phases);
            charge(&mut phases.apply, t);
        } else {
            let v: Vote = if packed {
                binary::Cursor(body).vote()
            } else {
                from_slice(body).unwrap()
            };
            charge(&mut phases.decode, t);
            let t = start();
            assert!(
                v.accepted <= v.promised && v.base.checked_add(v.suffix.len() as u64).is_some()
            );
            tip = v.tip;
            vote = Some(v);
            charge(&mut phases.apply, t);
        }
        at = end;
    }
    Ok((vote.expect("missing snapshot"), tip))
}

fn write_output(path: String, data: Vec<u8>) -> io::Result<()> {
    use std::io::Write;
    fs::File::create_new(path)?.write_all(&data)
}

fn sample(b: &[u8]) -> u64 {
    b.len() as u64 + u64::from(b.get(b.len() / 2).copied().unwrap_or_default())
}

fn main() -> io::Result<()> {
    let args: Vec<_> = env::args().collect();
    let packed = args[1].starts_with("bin-");
    let mode = args[1].strip_prefix("bin-").unwrap_or(&args[1]);
    let path = format!("{}/r3.{}", args[2], if packed { "bin" } else { "json" });
    if packed && mode == "init" {
        let v = Vote {
            id: 1,
            group: "1111,2222,3333".into(),
            promised: 3,
            ..Default::default()
        };
        return write_output(path, frame(b"R3VB", 0, &binary::vote(&v)));
    }
    let mut times = vec![];
    let begin;
    let mut witness = 0u64;
    let mut phases = Phases::default();
    if mode == "append" {
        let batches: Vec<Vec<Write>> =
            serde_json::from_slice(&fs::read(format!("{}/input", args[2]))?)?;
        begin = Instant::now();
        for (i, b) in batches.into_iter().enumerate() {
            let start = Instant::now();
            persist(packed, &path, i, b)?;
            times.push(start.elapsed().as_nanos());
        }
    } else {
        let runs = args[3].parse::<usize>().unwrap();
        begin = Instant::now();
        for _ in 0..runs {
            let start = Instant::now();
            let (v, tip) = replay(packed, &path, &mut phases)?;
            times.push(start.elapsed().as_nanos());
            if mode == "measure" {
                witness += v.slot + v.accepted + u64::from(tip);
                for (i, w) in v.value.iter().enumerate() {
                    witness += (i + 1) as u64
                        * (sample(w.subject.as_bytes()) + sample(w.payload.as_bytes()));
                }
                for (i, r) in v.suffix.iter().enumerate() {
                    let b = match &r.payload {
                        Payload::Json(s) => s.as_bytes(),
                        Payload::Binary(b) => b.as_slice(),
                    };
                    witness += (i + 1) as u64 * (r.sequence + sample(b));
                }
            }
            if mode == "verify" {
                if packed {
                    write_output(format!("{}/state", args[2]), binary::vote(&v))?;
                    println!("{tip}");
                    return Ok(());
                }
                println!("{}\n{tip}", serde_json::to_string(&v)?);
                return Ok(());
            }
        }
    }
    let elapsed = begin.elapsed().as_nanos();
    if mode == "measure" {
        println!("{witness}");
    }
    println!("{elapsed}");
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
