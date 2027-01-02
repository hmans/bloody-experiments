package main

import "unicode/utf8"

// The benchmark keeps the existing owned strings. Record payloads can
// also hold arbitrary bytes, including an encoded batch.
type cursor []byte

func (c *cursor) take(n int) []byte {
	require(n <= len(*c))
	b := (*c)[:n]
	*c = (*c)[n:]
	return b
}
func (c *cursor) u32() uint32 { return le.Uint32(c.take(4)) }
func (c *cursor) u64() uint64 { return le.Uint64(c.take(8)) }
func (c *cursor) text() string {
	b := c.take(int(c.u32()))
	require(utf8.Valid(b))
	return string(b)
}
func (c *cursor) count(min int) int {
	n := int(c.u32())
	require(n <= 65536 && n <= len(*c)/min)
	return n
}
func (c *cursor) batch() []Write {
	b := make([]Write, c.count(8))
	for i := range b {
		subject, payload := c.text(), c.text()
		b[i] = Write{&subject, &payload}
	}
	return b
}
func (c *cursor) vote() Vote {
	q := c.take(1)[0]
	require(q <= 1)
	v := Vote{Quorum: q == 1, Tip: c.u32(), Group: c.text(), Epoch: c.text(), ID: c.u64(), Promised: c.u64(), Accepted: c.u64(), Slot: c.u64(), Value: c.batch()}
	v.Suffix = make([]Record, c.count(16))
	for i := range v.Suffix {
		seq, subject, payload := c.u64(), c.text(), string(c.take(int(c.u32())))
		v.Suffix[i] = Record{&seq, &subject, &payload}
	}
	v.Base = c.u64()
	require(len(*c) == 0)
	return v
}
func (c *cursor) delta() Delta {
	p, t, tip := c.u64(), c.u64(), c.u32()
	d := Delta{p, &t, &tip, c.batch(), c.batch()}
	require(len(*c) == 0)
	return d
}

func putString(dst []byte, s string) []byte {
	require(len(s) <= limit)
	return append(le.AppendUint32(dst, uint32(len(s))), s...)
}
func batchSize(b []Write) int {
	require(len(b) <= 65536)
	n := 4
	for _, w := range b {
		n += 8 + len(*w.Subject) + len(*w.Payload)
	}
	require(n <= limit)
	return n
}
func putBatch(dst []byte, b []Write) []byte {
	dst = le.AppendUint32(dst, uint32(len(b)))
	for _, w := range b {
		dst = putString(dst, *w.Subject)
		dst = putString(dst, *w.Payload)
	}
	return dst
}
func packDelta(d Delta) []byte {
	b := make([]byte, 0, 20+batchSize(d.Accept)+batchSize(d.Learn))
	b = le.AppendUint64(b, d.Promised)
	b = le.AppendUint64(b, *d.Through)
	b = le.AppendUint32(b, *d.Tip)
	return putBatch(putBatch(b, d.Accept), d.Learn)
}
func packVote(v Vote) []byte {
	b := []byte{0}
	if v.Quorum {
		b[0] = 1
	}
	b = le.AppendUint32(b, v.Tip)
	b = putString(b, v.Group)
	b = putString(b, v.Epoch)
	for _, n := range []uint64{v.ID, v.Promised, v.Accepted, v.Slot} {
		b = le.AppendUint64(b, n)
	}
	b = putBatch(b, v.Value)
	b = le.AppendUint32(b, uint32(len(v.Suffix)))
	for _, r := range v.Suffix {
		b = le.AppendUint64(b, *r.Sequence)
		b = putString(b, *r.Subject)
		b = putString(b, *r.Payload)
	}
	return le.AppendUint64(b, v.Base)
}
