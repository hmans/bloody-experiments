use super::{Delta, LIMIT, Payload, Record, Vote, Write};

pub struct Cursor<'a>(pub &'a [u8]);
impl<'a> Cursor<'a> {
    fn take(&mut self, n: usize) -> &'a [u8] {
        let (head, rest) = self.0.split_at_checked(n).expect("short body");
        self.0 = rest;
        head
    }
    fn u32(&mut self) -> u32 {
        u32::from_le_bytes(self.take(4).try_into().unwrap())
    }
    fn u64(&mut self) -> u64 {
        u64::from_le_bytes(self.take(8).try_into().unwrap())
    }
    fn blob(&mut self) -> &'a [u8] {
        let n = self.u32();
        self.take(n as usize)
    }
    fn text(&mut self) -> String {
        std::str::from_utf8(self.blob()).unwrap().to_owned()
    }
    fn count(&mut self, min: usize) -> usize {
        let n = self.u32() as usize;
        assert!(n <= 65536 && n <= self.0.len() / min);
        n
    }
    fn batch(&mut self) -> Vec<Write> {
        (0..self.count(8))
            .map(|_| Write {
                subject: self.text(),
                payload: self.text(),
            })
            .collect()
    }
    pub fn vote(mut self) -> Vote {
        let q = self.take(1)[0];
        assert!(q <= 1);
        let v = Vote {
            quorum: q == 1,
            tip: self.u32(),
            group: self.text(),
            epoch: self.text(),
            id: self.u64(),
            promised: self.u64(),
            accepted: self.u64(),
            slot: self.u64(),
            value: self.batch(),
            suffix: (0..self.count(16))
                .map(|_| Record {
                    sequence: self.u64(),
                    subject: self.text(),
                    payload: Payload::Binary(self.blob().to_vec()),
                })
                .collect(),
            base: self.u64(),
        };
        assert!(self.0.is_empty());
        v
    }
    pub fn delta(mut self) -> Delta {
        let d = Delta {
            promised: self.u64(),
            through: self.u64(),
            tip: self.u32(),
            accept: self.batch(),
            learn: self.batch(),
        };
        assert!(self.0.is_empty());
        d
    }
}
fn blob(out: &mut Vec<u8>, b: &[u8]) {
    out.extend(u32::try_from(b.len()).unwrap().to_le_bytes());
    out.extend_from_slice(b);
}
fn size(b: &[Write]) -> usize {
    assert!(b.len() <= 65536);
    let n = 4 + b
        .iter()
        .map(|w| 8 + w.subject.len() + w.payload.len())
        .sum::<usize>();
    assert!(n <= LIMIT);
    n
}
fn put_batch(out: &mut Vec<u8>, b: &[Write]) {
    out.extend((b.len() as u32).to_le_bytes());
    for w in b {
        blob(out, w.subject.as_bytes());
        blob(out, w.payload.as_bytes());
    }
}
pub fn batch(b: &[Write]) -> Vec<u8> {
    let mut out = Vec::with_capacity(size(b));
    put_batch(&mut out, b);
    out
}
pub fn delta(d: &Delta) -> Vec<u8> {
    let mut out = Vec::with_capacity(20 + size(&d.accept) + size(&d.learn));
    out.extend(d.promised.to_le_bytes());
    out.extend(d.through.to_le_bytes());
    out.extend(d.tip.to_le_bytes());
    put_batch(&mut out, &d.accept);
    put_batch(&mut out, &d.learn);
    out
}
pub fn vote(v: &Vote) -> Vec<u8> {
    let mut out = vec![v.quorum as u8];
    out.extend(v.tip.to_le_bytes());
    blob(&mut out, v.group.as_bytes());
    blob(&mut out, v.epoch.as_bytes());
    for n in [v.id, v.promised, v.accepted, v.slot] {
        out.extend(n.to_le_bytes());
    }
    put_batch(&mut out, &v.value);
    out.extend((v.suffix.len() as u32).to_le_bytes());
    for r in &v.suffix {
        out.extend(r.sequence.to_le_bytes());
        blob(&mut out, r.subject.as_bytes());
        let Payload::Binary(b) = &r.payload else {
            unreachable!()
        };
        blob(&mut out, b);
    }
    out.extend(v.base.to_le_bytes());
    out
}
