package journal

import "core:encoding/endian"
import "core:encoding/json"
import "core:fmt"
import "core:mem/virtual"
import "core:os"
import "core:simd/arm"
import "core:strconv"
import "core:strings"
import p "core:sys/posix"
import "core:time"

LIMIT :: 8 << 20
Write :: struct {
	subject, payload: string,
}
Record :: struct {
	sequence:         u64,
	subject, payload: string,
}
Vote :: struct {
	quorum:                       bool,
	tip:                          u32,
	group, epoch:                 string,
	id, promised, accepted, slot: u64,
	value:                        []Write,
	suffix:                       [dynamic]Record,
	base:                         u64,
}
Delta :: struct {
	promised, through: u64,
	tip:               u32,
	accept, learn:     []Write,
}
Buffer :: [dynamic]byte

require :: proc(ok: bool, loc := #caller_location) {
	if !ok {
		fmt.eprintln("invalid journal or I/O error", loc)
		os.exit(1)
	}
}

@(enable_target_feature = "crc")
crc :: proc(data: []byte) -> u32 {
	c := ~u32(0)
	i := 0
	for ; i + 8 <= len(data); i += 8 {
		c = arm.__crc32cd(c, endian.unchecked_get_u64le(data[i:]))
	}
	for b in data[i:] {c = arm.__crc32cb(c, b)}
	return ~c
}

frame :: proc(magic: string, off: u64, body: []byte) -> []byte {
	b := make(Buffer, 0, len(body) + 28)
	append(&b, ..transmute([]byte)magic)
	put(&b, off)
	put(&b, u64(len(body)))
	put(&b, crc(body))
	put(&b, crc(b[:]))
	append(&b, ..body)
	return b[:]
}

file_size :: proc(fd: p.FD) -> int {
	st: p.stat_t
	require(p.fstat(fd, &st) == .OK && p.S_ISREG(st.st_mode))
	require(st.st_size >= 0 && st.st_size <= LIMIT)
	return int(st.st_size)
}

persist :: proc(path: cstring, packed: bool, i: int, batch: []Write) {
	fd := p.open(path, {.RDWR, .NOFOLLOW}, {})
	require(fd != -1)
	off := file_size(fd)
	require(off > 0 && i < 256)
	d := Delta{3, u64(i), u32(i + 1), batch, nil}
	body := packed ? pack_delta(d) : json_delta(d)
	require(len(body) + 28 <= LIMIT - off)
	data := frame(packed ? "R3DB" : "R3D3", u64(off), body)
	for n := 0; n < len(data); {
		wrote := p.pwrite(fd, raw_data(data[n:]), uint(len(data)) - uint(n), p.off_t(off + n))
		if wrote <= 0 {
			p.close(fd)
			require(false)
		}
		n += int(wrote)
	}
	F_FULLFSYNC :: p.FCNTL_Cmd(51)
	ok := p.fcntl(fd, F_FULLFSYNC, i32(0)) == 0
	p.close(fd)
	require(ok)
}

certify :: proc(v: ^Vote, seq: u64, batch: []Write, packed: bool) {
	b := make(Buffer, 0, batch_size(batch))
	if packed {put_batch(&b, batch)} else {json_batch(&b, batch)}
	append(&v.suffix, Record{seq, "r3.batch", string(b[:])})
}

advance :: proc(v: ^Vote, d: Delta, packed: bool) {
	prior := v.base + u64(len(v.suffix))
	require(d.promised >= v.promised && d.promised != 0 && d.through >= prior)
	certified := d.through
	if len(d.learn) > 0 {
		require(len(d.accept) == 0 && certified > prior)
		certified -= 1
	}
	if certified > prior {
		require(
			certified == prior + 1 &&
			v.slot == certified &&
			v.accepted != 0 &&
			v.accepted == v.promised &&
			len(v.value) > 0,
		)
		certify(v, certified, v.value, packed)
	}
	if len(d.learn) > 0 {certify(v, d.through, d.learn, packed)}
	if d.through > prior {
		v.slot, v.accepted, v.value = 0, 0, nil
	}
	v.promised = d.promised
	if len(d.accept) > 0 {
		if v.accepted == v.promised {
			require(len(v.value) == len(d.accept))
			for w, i in d.accept {require(w == v.value[i])}
		}
		require(d.through < max(u64))
		v.slot, v.accepted, v.value = d.through + 1, d.promised, d.accept
	}
}

replay :: proc(path: cstring, packed: bool) -> (v: Vote, tip: u32) {
	fd := p.open(path, {.NOFOLLOW, .NONBLOCK}, {})
	require(fd != -1)
	data := make([]byte, file_size(fd))
	for n := 0; n < len(data); {
		got := p.read(fd, raw_data(data[n:]), uint(len(data)) - uint(n))
		require(got > 0)
		n += int(got)
	}
	p.close(fd)
	at, count := 0, 0
	for len(data) - at >= 28 {
		h := data[at:at + 28]
		magic := packed ? "R3DB" : "R3D3"
		if at == 0 {magic = packed ? "R3VB" : "R3V3"}
		require(string(h[:4]) == magic && crc(h[:24]) == endian.unchecked_get_u32le(h[24:]))
		require(endian.unchecked_get_u64le(h[4:]) == u64(at))
		size := endian.unchecked_get_u64le(h[12:])
		require(size > 0 && size <= u64(LIMIT - at - 28))
		end := at + 28 + int(size)
		if end > len(data) {break}
		body := data[at + 28:end]
		require(crc(body) == endian.unchecked_get_u32le(h[20:]) && count <= 256)
		if at == 0 {
			v = packed ? unpack_vote(body) : json_vote(body)
			require(v.accepted <= v.promised && v.base <= max(u64) - u64(len(v.suffix)))
			tip = v.tip
		} else {
			d := packed ? unpack_delta(body) : read_delta(body)
			advance(&v, d, packed)
			tip = d.tip
		}
		count += 1
		at = end
	}
	require(at != 0)
	return
}

write_output :: proc(path: cstring, data: []byte) {
	fd := p.open(path, {.WRONLY, .CREAT, .EXCL}, {.IRUSR, .IWUSR})
	require(fd != -1)
	for n := 0; n < len(data); {
		wrote := p.write(fd, raw_data(data[n:]), uint(len(data)) - uint(n))
		require(wrote > 0)
		n += int(wrote)
	}
	require(p.close(fd) == .OK)
}

sample :: proc(s: string) -> u64 {
	if len(s) == 0 {return 0}
	return u64(len(s)) + u64(s[len(s) / 2])
}

main :: proc() {
	mode, root := os.args[1], os.args[2]
	packed := strings.has_prefix(mode, "bin-")
	if packed {mode = mode[4:]}
	path := strings.clone_to_cstring(root_path(root, packed ? "r3.bin" : "r3.json"))
	if mode == "init" {
		require(packed)
		v := Vote {
			id       = 1,
			group    = "1111,2222,3333",
			promised = 3,
		}
		write_output(path, frame("R3VB", 0, pack_vote(v)))
		return
	}
	runs, ok := strconv.parse_int(os.args[3])
	require(ok)
	batches: [][]Write
	if mode == "append" {
		input, err := os.read_entire_file(root_path(root, "input"), context.allocator)
		require(err == nil && json.unmarshal(input, &batches, .JSON) == nil)
		runs = len(batches)
	}
	times := make([]i64, runs)
	// All per-operation allocations belong to one generation. Keep the
	// input and samples outside it. Reset only after consuming the vote.
	arena: virtual.Arena
	require(virtual.arena_init_static(&arena, 256 << 20) == nil)
	defer virtual.arena_destroy(&arena)
	witness: u64
	begin := time.tick_now()
	for i in 0 ..< runs {
		context.allocator = virtual.arena_allocator(&arena)
		start := time.tick_now()
		if mode == "append" {
			persist(path, packed, i, batches[i])
			times[i] = i64(time.tick_since(start))
		} else {
			v, tip := replay(path, packed)
			times[i] = i64(time.tick_since(start))
			if mode == "measure" {
				witness += v.slot + v.accepted + u64(tip)
				for w, i in v.value {witness += u64(i + 1) * (sample(w.subject) + sample(w.payload))}
				for r, i in v.suffix {witness += u64(i + 1) * (r.sequence + sample(r.payload))}
			}
			if mode == "verify" {
				if packed {
					write_output(strings.clone_to_cstring(root_path(root, "state")), pack_vote(v))
				} else {
					out, err := json.marshal(v)
					require(err == nil)
					fmt.println(string(out))
				}
				fmt.println(tip)
				return
			}
		}
		virtual.arena_free_all(&arena)
	}
	elapsed := i64(time.tick_since(begin))
	if mode == "measure" {fmt.println(witness)}
	fmt.println(elapsed)
	out, err := json.marshal(times)
	require(err == nil)
	fmt.println(string(out))
}

root_path :: proc(root, file: string) -> string {
	return fmt.aprintf("%s/%s", root, file)
}
