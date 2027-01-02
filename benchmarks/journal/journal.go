package main

import (
	"encoding/binary"
	"encoding/json/v2"
	"fmt"
	"hash/crc32"
	"io"
	"os"
	"runtime"
	"strconv"
	"time"

	"golang.org/x/sys/unix"
)

const limit = 8 << 20

type Write struct {
	Subject *string `json:"subject"`
	Payload *string `json:"payload"`
}

type Record struct {
	Sequence *uint64 `json:"sequence"`
	Subject  *string `json:"subject"`
	Payload  *string `json:"payload"`
}

type Vote struct {
	Quorum   bool     `json:"quorum"`
	Tip      uint32   `json:"tip"`
	Group    string   `json:"group"`
	Epoch    string   `json:"epoch"`
	ID       uint64   `json:"id"`
	Promised uint64   `json:"promised"`
	Accepted uint64   `json:"accepted"`
	Slot     uint64   `json:"slot"`
	Value    []Write  `json:"value"`
	Suffix   []Record `json:"suffix"`
	Base     uint64   `json:"base"`
}

type Delta struct {
	Promised uint64  `json:"promised"`
	Through  *uint64 `json:"through"`
	Tip      *uint32 `json:"tip"`
	Accept   []Write `json:"accept"`
	Learn    []Write `json:"learn"`
}

func must(err error) {
	if err != nil {
		panic(err)
	}
}
func require(ok bool) {
	if !ok {
		panic("invalid journal")
	}
}
func encode(v any) []byte { data, err := json.Marshal(v); must(err); return data }

var le = binary.LittleEndian
var table = crc32.MakeTable(crc32.Castagnoli)

func crc(data []byte) uint32 { return crc32.Checksum(data, table) }

func persist(path string, i int, batch []Write) {
	f, err := os.OpenFile(path, os.O_RDWR|unix.O_NOFOLLOW, 0)
	must(err)
	defer f.Close()
	info, err := f.Stat()
	must(err)
	off := info.Size()
	require(off > 0 && off <= limit && i < 256)
	through, tip := uint64(i), uint32(i+1)
	body := encode(Delta{3, &through, &tip, batch, []Write{}})
	require(len(body)+28 <= limit-int(off))
	frame := make([]byte, 0, 28+len(body))
	frame = append(frame, "R3D3"...)
	frame = le.AppendUint64(frame, uint64(off))
	frame = le.AppendUint64(frame, uint64(len(body)))
	frame = le.AppendUint32(frame, crc(body))
	frame = le.AppendUint32(frame, crc(frame))
	frame = append(frame, body...)
	// File.WriteAt loops over short positional writes.
	n, err := f.WriteAt(frame, off)
	must(err)
	require(n == len(frame))
	_, err = unix.FcntlInt(f.Fd(), unix.F_FULLFSYNC, 0)
	must(err)
}

var decodeFrame = func(body []byte, v any) error { return json.Unmarshal(body, v) }
var encodeBatch = encode

var phases struct{ Read, Frame, Decode, Apply, Encode int64 }

func batchJSON(batch []Write) string {
	var start time.Time
	if profile {
		start = time.Now()
	}
	result := string(encodeBatch(batch))
	if profile {
		phases.Encode += time.Since(start).Nanoseconds()
	}
	return result
}

func record(sequence uint64, payload string) Record {
	subject := "r3.batch"
	return Record{&sequence, &subject, &payload}
}

func (v *Vote) advance(d Delta) {
	prior := v.Base + uint64(len(v.Suffix))
	require(d.Promised >= v.Promised && d.Promised != 0 && *d.Through >= prior)
	certified := *d.Through
	if len(d.Learn) > 0 {
		require(len(d.Accept) == 0 && certified > prior)
		certified--
	}
	if certified > prior {
		require(certified == prior+1 && v.Slot == certified && v.Accepted != 0 && v.Accepted == v.Promised && len(v.Value) > 0)
		v.Suffix = append(v.Suffix, record(certified, batchJSON(v.Value)))
	}
	if len(d.Learn) > 0 {
		v.Suffix = append(v.Suffix, record(*d.Through, batchJSON(d.Learn)))
	}
	if *d.Through > prior {
		v.Slot = 0
		v.Accepted = 0
		v.Value = []Write{}
	}
	v.Promised = d.Promised
	if len(d.Accept) > 0 {
		require(v.Accepted != v.Promised || batchJSON(v.Value) == batchJSON(d.Accept))
		v.Slot = *d.Through + 1
		v.Accepted = v.Promised
		v.Value = d.Accept
	}
}

func validate(batch []Write) {
	require(batch != nil)
	for _, item := range batch {
		require(item.Subject != nil && item.Payload != nil)
	}
}

func replay(path string) (Vote, uint32) {
	var start time.Time
	if profile {
		start = time.Now()
	}
	f, err := os.OpenFile(path, os.O_RDONLY|unix.O_NOFOLLOW|unix.O_NONBLOCK, 0)
	must(err)
	defer f.Close()
	info, err := f.Stat()
	must(err)
	require(info.Mode().IsRegular() && info.Size() <= limit)
	data := make([]byte, info.Size())
	_, err = io.ReadFull(f, data)
	must(err)
	if profile {
		phases.Read += time.Since(start).Nanoseconds()
	}
	v := Vote{Value: []Write{}, Suffix: []Record{}}
	var tip uint32
	at := 0
	for count := 0; len(data)-at >= 28; count++ {
		if profile {
			start = time.Now()
		}
		h := data[at : at+28]
		magic := "R3D3"
		if at == 0 {
			magic = "R3V3"
		}
		require(crc(h[:24]) == le.Uint32(h[24:]) && string(h[:4]) == magic && le.Uint64(h[4:]) == uint64(at))
		size := le.Uint64(h[12:])
		require(size > 0 && size <= uint64(limit-at-28))
		end := at + 28 + int(size)
		if end > len(data) {
			break
		}
		body := data[at+28 : end]
		require(crc(body) == le.Uint32(h[20:]) && count <= 256)
		if profile {
			phases.Frame += time.Since(start).Nanoseconds()
			start = time.Now()
		}
		if at == 0 {
			must(decodeFrame(body, &v))
			if profile {
				phases.Decode += time.Since(start).Nanoseconds()
				start = time.Now()
			}
			validate(v.Value)
			require(v.Suffix != nil && v.Accepted <= v.Promised)
			for _, r := range v.Suffix {
				require(r.Sequence != nil && r.Subject != nil && r.Payload != nil)
			}
			tip = v.Tip
		} else {
			d := Delta{Accept: []Write{}, Learn: []Write{}}
			must(decodeFrame(body, &d))
			if profile {
				phases.Decode += time.Since(start).Nanoseconds()
				start = time.Now()
			}
			require(d.Through != nil && d.Tip != nil)
			validate(d.Accept)
			validate(d.Learn)
			v.advance(d)
			tip = *d.Tip
		}
		if profile {
			phases.Apply += time.Since(start).Nanoseconds()
		}
		at = end
	}
	require(at != 0)
	return v, tip
}

func main() {
	var before, after runtime.MemStats
	mode, root := os.Args[1], os.Args[2]
	path := root + "/r3.json"
	var times []int64
	var loop time.Time
	if mode == "append" {
		data, err := os.ReadFile(root + "/input")
		must(err)
		var batches [][]Write
		must(json.Unmarshal(data, &batches))
		loop = time.Now()
		for i, b := range batches {
			start := time.Now()
			persist(path, i, b)
			times = append(times, time.Since(start).Nanoseconds())
		}
	} else {
		runs, err := strconv.Atoi(os.Args[3])
		must(err)
		if mode == "alloc" {
			runtime.ReadMemStats(&before)
		}
		loop = time.Now()
		for range runs {
			start := time.Now()
			v, tip := replay(path)
			times = append(times, time.Since(start).Nanoseconds())
			if mode == "verify" {
				fmt.Println(string(encode(v)))
				fmt.Println(tip)
				return
			}
		}
	}
	fmt.Println(time.Since(loop).Nanoseconds())
	if mode == "alloc" {
		runtime.ReadMemStats(&after)
		fmt.Println(after.Mallocs-before.Mallocs, after.TotalAlloc-before.TotalAlloc, after.Frees-before.Frees, after.TotalAlloc-before.TotalAlloc+before.HeapAlloc-after.HeapAlloc, after.NumGC-before.NumGC)
		return
	}
	fmt.Println(string(encode(times)))
	if profile {
		fmt.Println(phases.Read, phases.Frame, phases.Decode, phases.Apply-phases.Encode, phases.Encode)
	}
}
