package journal

import "core:encoding/json"
import "core:strconv"
import "core:unicode/utf8"

// Use the core tokenizer with explicit schema checks for required fields.
// unquote_string allocates even on the unescaped fast path.
Parser :: struct {
	t:       json.Tokenizer,
	current: json.Token,
}
next :: proc(p: ^Parser) {
	err: json.Error
	p.current, err = json.get_token(&p.t)
	if err == .EOF {require(p.current.kind == .EOF && p.current.offset == len(p.t.data)); return}
	require(err == nil)
}
parser :: proc(data: []byte) -> (p: Parser) {
	require(utf8.valid_string(string(data)))
	p.t = json.make_tokenizer(string(data), .JSON, true)
	next(&p)
	return
}
expect :: proc(p: ^Parser, kind: json.Token_Kind) {
	require(p.current.kind == kind)
	next(p)
}
number :: proc(p: ^Parser, limit := max(u64)) -> u64 {
	n, ok := strconv.parse_u64(p.current.text, 10)
	require(ok && n <= limit)
	expect(p, .Integer)
	return n
}
// The pinned tokenizer can accept non-hex letters in Unicode escapes.
// unquote_string assumes a valid escape and can return a truncated prefix.
hex_unit :: proc(s: string) -> u32 {
	require(len(s) >= 4)
	n: u32
	for i in 0 ..< 4 {
		c := s[i]
		n *= 16
		switch c {
		case '0' ..= '9':
			n += u32(c - '0')
		case 'a' ..= 'f':
			n += u32(c - 'a') + 10
		case 'A' ..= 'F':
			n += u32(c - 'A') + 10
		case:
			require(false)
		}
	}
	return n
}
check_escapes :: proc(s: string) {
	for i := 1; i < len(s) - 1; i += 1 {
		require(s[i] >= 32)
		if s[i] != '\\' {continue}
		i += 1
		switch s[i] {
		case '"', '\\', '/', 'b', 'f', 'n', 'r', 't':
		case 'u':
			n := hex_unit(s[i + 1:])
			i += 4
			if n >= 0xd800 && n <= 0xdbff {
				require(i + 6 < len(s) && s[i + 1:i + 3] == `\u`)
				low := hex_unit(s[i + 3:])
				require(low >= 0xdc00 && low <= 0xdfff)
				i += 6
			} else {require(n < 0xdc00 || n > 0xdfff)}
		case:
			require(false)
		}
	}
}
quoted :: proc(p: ^Parser) -> string {
	require(p.current.kind == .String)
	check_escapes(p.current.text)
	s, err := json.unquote_string(p.current, .JSON)
	require(err == nil)
	next(p)
	return s
}
key :: proc(p: ^Parser, seen: ^u32, keys: []string) -> int {
	if seen^ != 0 {expect(p, .Comma)}
	name := p.current.text
	expect(p, .String)
	expect(p, .Colon)
	for k, i in keys {
		if name == k {
			bit := u32(1) << uint(i)
			require(seen^ & bit == 0)
			seen^ |= bit
			return i
		}
	}
	require(false)
	return -1
}
items :: proc(p: ^Parser, $T: typeid) -> [dynamic]T {
	a: [dynamic]T
	expect(p, .Open_Bracket)
	for p.current.kind != .Close_Bracket {
		require(len(a) < 65536)
		if len(a) > 0 {expect(p, .Comma)}
		expect(p, .Open_Brace)
		seen: u32
		w: T
		for p.current.kind != .Close_Brace {
			switch key(p, &seen, {`"subject"`, `"payload"`, `"sequence"`}) {
			case 0:
				w.subject = quoted(p)
			case 1:
				w.payload = quoted(p)
			case 2:
				when T == Record {w.sequence = number(p)} else {require(false)}
			}
		}
		require(seen == (T == Record ? 7 : 3))
		next(p)
		append(&a, w)
	}
	next(p)
	return a
}
json_vote :: proc(data: []byte) -> (v: Vote) {
	p := parser(data)
	expect(&p, .Open_Brace)
	seen: u32
	for p.current.kind != .Close_Brace {
		switch key(
			&p,
			&seen,
			{
				`"quorum"`,
				`"tip"`,
				`"group"`,
				`"epoch"`,
				`"id"`,
				`"promised"`,
				`"accepted"`,
				`"slot"`,
				`"value"`,
				`"suffix"`,
				`"base"`,
			},
		) {
		case 0:
			require(p.current.kind == .True || p.current.kind == .False)
			v.quorum = p.current.kind == .True
			next(&p)
		case 1:
			v.tip = u32(number(&p, u64(max(u32))))
		case 2:
			v.group = quoted(&p)
		case 3:
			v.epoch = quoted(&p)
		case 4:
			v.id = number(&p)
		case 5:
			v.promised = number(&p)
		case 6:
			v.accepted = number(&p)
		case 7:
			v.slot = number(&p)
		case 8:
			v.value = items(&p, Write)[:]
		case 9:
			v.suffix = items(&p, Record)
		case 10:
			v.base = number(&p)
		}
	}
	next(&p)
	require(p.current.kind == .EOF)
	return
}
read_delta :: proc(data: []byte) -> (d: Delta) {
	p := parser(data)
	expect(&p, .Open_Brace)
	seen: u32
	for p.current.kind != .Close_Brace {
		switch key(&p, &seen, {`"promised"`, `"through"`, `"tip"`, `"accept"`, `"learn"`}) {
		case 0:
			d.promised = number(&p)
		case 1:
			d.through = number(&p)
		case 2:
			d.tip = u32(number(&p, u64(max(u32))))
		case 3:
			d.accept = items(&p, Write)[:]
		case 4:
			d.learn = items(&p, Write)[:]
		}
	}
	next(&p)
	require(p.current.kind == .EOF && seen & 7 == 7)
	return
}

// Match the compact production encoding, including raw Unicode.
add :: proc(b: ^Buffer, s: string) {append(b, ..transmute([]byte)s)}
quote :: proc(b: ^Buffer, s: string) {
	append(b, '"')
	start := 0
	for i in 0 ..< len(s) {
		c := s[i]
		if c >= 32 && c != '"' && c != '\\' {continue}
		add(b, s[start:i])
		append(b, '\\')
		switch c {
		case '"', '\\':
			append(b, c)
		case '\n':
			append(b, 'n')
		case '\r':
			append(b, 'r')
		case '\t':
			append(b, 't')
		case '\b':
			append(b, 'b')
		case '\f':
			append(b, 'f')
		case:
			hex := "0123456789abcdef"
			append(b, 'u', '0', '0', hex[c >> 4], hex[c & 15])
		}
		start = i + 1
	}
	add(b, s[start:])
	append(b, '"')
}
json_batch :: proc(b: ^Buffer, batch: []Write) {
	append(b, '[')
	for w, i in batch {
		if i > 0 {append(b, ',')}
		add(b, `{"subject":`)
		quote(b, w.subject)
		add(b, `,"payload":`)
		quote(b, w.payload)
		append(b, '}')
	}
	append(b, ']')
}
json_delta :: proc(d: Delta) -> []byte {
	b := make(Buffer, 0, 96 + batch_size(d.accept) + batch_size(d.learn))
	buf: [20]byte
	add(&b, `{"promised":`)
	add(&b, strconv.write_uint(buf[:], d.promised, 10))
	add(&b, `,"through":`)
	add(&b, strconv.write_uint(buf[:], d.through, 10))
	add(&b, `,"tip":`)
	add(&b, strconv.write_uint(buf[:], u64(d.tip), 10))
	add(&b, `,"accept":`)
	json_batch(&b, d.accept)
	add(&b, `,"learn":`)
	json_batch(&b, d.learn)
	append(&b, '}')
	return b[:]
}
