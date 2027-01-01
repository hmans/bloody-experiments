"""Socket-level checks of the standalone broker."""
from bench import *
def closed(s):
    try:
        assert s.recv(1)==b''
    except ConnectionResetError: pass

def malformed():
    for bad in (b'GET ',struct.pack('!I',1049094),frame(255),pub(b'a.*'),pub(b'a',reply=b'>'),
                pub(b'a',b'x'*1048577),pub(b'\xff'),sub(b'a.>.b'),sub(b'x')*2,
                frame(3,sid=42),struct.pack('!IBBBI',7,1,1,2,0),frame(4,data=b'a')):
        with connect() as s:
            try: s.sendall(bad)
            except (ConnectionResetError,BrokenPipeError): continue
            closed(s)
    with connect() as s: barrier(s)

def delivery():
    with connect() as a, connect() as b:
        barrier(a,sub(b'a.*')+sub(b'a.>',sid=2))
        packet=pub(b'a.b',b'\xff\0',b'r')
        expected=msg(b'a.b',b'\xff\0',b'r')+msg(b'a.b',b'\xff\0',b'r',2)
        for k in range(1,len(packet)):
            b.sendall(packet[:k])
            time.sleep(.001)
            b.sendall(packet[k:])
            assert read(a,len(expected))==expected
        barrier(b,pub(b'a')+pub(b'a.b.c'))
        assert read(a,16)==msg(b'a.b.c',sid=2)
        barrier(a,frame(3,sid=1))
        barrier(b,pub(b'a.b'))
        assert read(a,14)==msg(b'a.b',sid=2)
        barrier(a,frame(3,sid=2))
        barrier(b,pub(b'a.b'))
        barrier(a)
        payload=bytes(range(256))*4096
        barrier(a,sub(b'big'))
        b.sendall(pub(b'big',payload))
        assert read(a,len(payload)+14)==msg(b'big',payload)
        barrier(a)
        a.sendall(sub(b'echo',sid=2)+pub(b'echo',b'self')+ping)
        assert read(a,30)==msg(b'echo',b'self',sid=2)+pong
        # Self-delivery precedes the barrier.
def cache_edits():
    with connect() as s:
        s.sendall(sub(b'x')+pub(b'x')+frame(3,sid=1)+pub(b'x')+
                  sub(b'x',sid=7)+pub(b'x')+ping)
        want=msg(b'x')+msg(b'x',sid=7)+pong
        assert read(s,len(want))==want

def concurrent():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    with connect() as subber, ThreadPoolExecutor(8) as pool:
        barrier(subber,sub(b'test.*'))
        ready=Barrier(8,timeout=5)
        def sender(i):
            with connect() as s:
                data=b''.join(pub(f'test.{i}'.encode(),struct.pack('!I',k)) for k in range(4096))
                ready.wait()
                barrier(s,data)
        jobs=[pool.submit(sender,i) for i in range(8)]
        buf=read(subber,8*4096*21)
        seen=[0]*8
        for off in range(0,len(buf),21):
            i=buf[off+16]-48
            assert 0<=i<8
            assert buf[off:off+21]==msg(f'test.{i}'.encode(),struct.pack('!I',seen[i]))
            seen[i]+=1
        for job in jobs: job.result()
        assert seen==[4096]*8
        barrier(subber)

def requests():
    with connect() as a, connect() as b:
        barrier(a,sub(b'inbox.*'))
        barrier(b,sub(b'echo'))
        ids=[f'inbox.{j}'.encode() for j in range(64)]
        a.sendall(b''.join(pub(b'echo',i,i) for i in ids))
        want=b''.join(msg(b'echo',i,i) for i in ids)
        assert read(b,len(want))==want
        b.sendall(b''.join(pub(i,i) for i in reversed(ids)))
        want=b''.join(msg(i,i) for i in reversed(ids))
        assert read(a,len(want))==want

def groups():
    with connect() as a,connect() as b,connect() as c:
        barrier(a,sub(b'q',b'one')+sub(b'q',b'two',2))
        barrier(b,sub(b'q',b'one'))
        barrier(c,sub(b'q'))
        c.sendall(pub(b'q')*2)
        want=msg(b'q')+msg(b'q',sid=2)*2
        assert read(a,len(want))==want
        assert read(b,12)==msg(b'q')
        assert read(c,24)==msg(b'q')*2
        barrier(b,frame(3,sid=1))
        barrier(a,pub(b'unrelated'))
        c.sendall(pub(b'q'))
        assert read(a,24)==msg(b'q')+msg(b'q',sid=2)
        barrier(b)

def limits():
    with ExitStack() as stack:
        peers=[]
        for i in range(64):
            s=stack.enter_context(connect())
            barrier(s)
            peers.append(s)
        with connect() as extra:
            extra.sendall(ping)
            closed(extra)
        peers[0].sendall(b'\0')
        peers[0].settimeout(8)
        closed(peers[0])
        barrier(peers[-1])

def stalled():
    with connect() as slow,connect() as fast,connect() as p:
        slow.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,32768)
        for s in (slow,fast): barrier(s,sub(b's'))
        for i in range(64):
            data=bytes([i])*32768
            p.sendall(pub(b's',data)*8)
            want=msg(b's',data)*8
            assert read(fast,len(want))==want
        barrier(p)
        try:
            while slow.recv(65536): pass
        except ConnectionResetError: pass
        barrier(fast)

if __name__=='__main__':
    with server():
        for fn in (delivery,cache_edits,requests,groups,concurrent,malformed,stalled,limits):
            fn()
            print(fn.__name__,'passed')
        for _ in range(256):
            with connect() as s: barrier(s,sub(b'x'))
        print('reuse passed')
