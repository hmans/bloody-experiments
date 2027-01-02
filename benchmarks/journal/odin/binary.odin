package journal

import "core:encoding/endian"
import "core:strings"
import "core:unicode/utf8"

// This benchmark only builds on little-endian Apple silicon.
#assert(ODIN_ENDIAN == .Little)
put :: proc {
	put32,
	put64,
}
put32 :: proc(b: ^Buffer, n: u32) {
	bytes := transmute([4]byte)n
	append(b, ..bytes[:])
}
put64 :: proc(b: ^Buffer, n: u64) {
	bytes := transmute([8]byte)n
	append(b, ..bytes[:])
}
put_string :: proc(b: ^Buffer, s: string) {
	put(b, u32(len(s)))
	append(b, ..transmute([]byte)s)
}
batch_size :: proc(batch: []Write) -> int {
	require(len(batch) <= 65536)
	n := 4
	for w in batch {n += 8 + len(w.subject) + len(w.payload)}
	require(n <= LIMIT)
	return n
}
put_batch :: proc(b: ^Buffer, batch: []Write) {
	put(b, u32(len(batch)))
	for w in batch {
		put_string(b, w.subject)
		put_string(b, w.payload)
	}
}
pack_delta :: proc(d: Delta) -> []byte {
	b := make(Buffer, 0, 20 + batch_size(d.accept) + batch_size(d.learn))
	put(&b, d.promised)
	put(&b, d.through)
	put(&b, d.tip)
	put_batch(&b, d.accept)
	put_batch(&b, d.learn)
	return b[:]
}
pack_vote :: proc(v: Vote) -> []byte {
	b: Buffer
	append(&b, byte(v.quorum))
	put(&b, v.tip)
	put_string(&b, v.group)
	put_string(&b, v.epoch)
	for n in ([4]u64{v.id, v.promised, v.accepted, v.slot}) {put(&b, n)}
	put_batch(&b, v.value)
	put(&b, u32(len(v.suffix)))
	for r in v.suffix {
		put(&b, r.sequence)
		put_string(&b, r.subject)
		put_string(&b, r.payload)
	}
	put(&b, v.base)
	return b[:]
}

Cursor :: struct {
	data: []byte,
}
take :: proc(c: ^Cursor, n: int) -> []byte {
	require(n <= len(c.data))
	b := c.data[:n]
	c.data = c.data[n:]
	return b
}
read32 :: proc(c: ^Cursor) -> u32 {return endian.unchecked_get_u32le(take(c, 4))}
read64 :: proc(c: ^Cursor) -> u64 {return endian.unchecked_get_u64le(take(c, 8))}
text :: proc(c: ^Cursor, validate := true) -> string {
	n := read32(c)
	s := string(take(c, int(n)))
	require(!validate || utf8.valid_string(s))
	return strings.clone(s)
}
count :: proc(c: ^Cursor, width: int) -> int {
	n := int(read32(c))
	require(n <= 65536 && n <= len(c.data) / width)
	return n
}
read_batch :: proc(c: ^Cursor) -> []Write {
	b := make([]Write, count(c, 8))
	for &w in b {
		w.subject = text(c)
		w.payload = text(c)
	}
	return b
}
unpack_vote :: proc(data: []byte) -> (v: Vote) {
	c := Cursor{data}
	q := take(&c, 1)[0]
	require(q <= 1)
	v.quorum = q == 1
	v.tip = read32(&c)
	v.group = text(&c)
	v.epoch = text(&c)
	v.id = read64(&c)
	v.promised = read64(&c)
	v.accepted = read64(&c)
	v.slot = read64(&c)
	v.value = read_batch(&c)
	v.suffix = make([dynamic]Record, count(&c, 16))
	for &r in v.suffix {
		r.sequence = read64(&c)
		r.subject = text(&c)
		r.payload = text(&c, false)
	}
	v.base = read64(&c)
	require(len(c.data) == 0)
	return
}
unpack_delta :: proc(data: []byte) -> (d: Delta) {
	c := Cursor{data}
	d.promised = read64(&c)
	d.through = read64(&c)
	d.tip = read32(&c)
	d.accept = read_batch(&c)
	d.learn = read_batch(&c)
	require(len(c.data) == 0)
	return
}
