"""Loopback benchmark. Verify entire wire output in blocks without per-message Python IO."""
import os, socket, struct, subprocess, time, statistics, sys
from contextlib import contextmanager, ExitStack
from pathlib import Path


if not __debug__: raise RuntimeError("Run with Python assertions enabled")
PORT = int(os.environ.get('GEORDI_PORT',21860))+8
BIN = Path(__file__).resolve().parent / os.environ.get('CORE','bloodflow')
def frame(op, subject=b'', aux=b'', data=b'', sid=0):
    return struct.pack('!IBBBI',7+len(subject)+len(aux)+len(data),op,len(subject),len(aux),sid)+subject+aux+data
def pub(s,data=b'',reply=b''): return frame(1,s,reply,data)
def sub(s,queue=b'',sid=1): return frame(2,s,queue,sid=sid)
def msg(s,data=b'',reply=b'',sid=1): return frame(5,s,reply,data,sid)
ping,pong = frame(4),frame(6)

def read(sock,n):
    out = bytearray(n)
    v = memoryview(out)
    while v:
        k = sock.recv_into(v)
        if not k: raise EOFError
        v = v[k:]
    return out

def barrier(sock,commands=b''):
    sock.sendall(commands+ping)
    assert read(sock,len(pong))==pong

def connect():
    s=socket.create_connection(('127.0.0.1',PORT),timeout=10)
    s.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
    return s

@contextmanager
def server():
    with socket.socket() as check:
        check.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        check.bind(("127.0.0.1",PORT))
    with subprocess.Popen([BIN,str(PORT)]) as proc:
        try:
            for _ in range(100):
                if proc.poll() is not None: raise RuntimeError('startup failed')
                try:
                    with connect() as s: barrier(s)
                    break
                except ConnectionRefusedError: time.sleep(.01)
            else: raise TimeoutError
            yield proc
        finally:
            proc.terminate()
            proc.wait()

def throughput(size,fan,pattern=b'events.x',mixed=False,queue=False):
    subject=b'events.x'
    n=min(4096,524288//(size+19))
    n-=n%fan
    rounds=max(32,min(2048,536870912//(n*size)))
    if "--long" in sys.argv: rounds=16384
    def packets(fn,start,step):
        return b''.join(fn(f'events.{i%10}'.encode() if mixed else subject,struct.pack('!Q',i).ljust(size,b'x')) for i in range(start,n,step))
    tx=packets(pub,0,1)
    expected=[packets(msg,i if queue else 0,fan if queue else 1) for i in range(fan)]
    with ExitStack() as stack:
        receivers=[stack.enter_context(connect()) for _ in range(fan)]
        for s in receivers: barrier(s,sub(pattern,b'jobs' if queue else b''))
        p=stack.enter_context(connect())
        def run(count):
            start=time.perf_counter()
            for j in range(count):
                # Change the first sequence per block, so repeat blocks are detectable.
                tag=struct.pack('!Q',n+j)
                txbuf[19:27]=tag
                expected[0][19:27]=tag
                p.sendall(txbuf)
                for i,s in enumerate(receivers):
                    want=expected[i if queue else 0]
                    assert read(s,len(want))==want
            elapsed=time.perf_counter()-start
            barrier(p)
            for s in receivers: barrier(s)
            return n*count/elapsed
        txbuf=bytearray(tx)
        expected=list(map(bytearray,expected))
        run(3)
        if "--long" in sys.argv:
            until=time.perf_counter()+1
            while time.perf_counter()<until: run(128)
        samples=[run(rounds) for _ in range(3)]
        rate=statistics.median(samples)
        deliveries=rate*(1 if queue else fan)
        print(size,fan,pattern.decode() if not mixed else 'rotating','queue' if queue else 'broadcast',rounds*n,round(rate),round(deliveries),round(deliveries*size/1e6,1),round(min(samples)),round(max(samples)),flush=True)

def fanin():
    # Bound outstanding bytes across all eight TCP sockets to about 1 MiB.
    n=896
    with ExitStack() as stack:
        r=stack.enter_context(connect())
        barrier(r,sub(b'events.x'))
        pubs=[stack.enter_context(connect()) for _ in range(8)]
        def run(count):
            start=time.perf_counter()
            for j in range(count):
                payload=struct.pack('!I',j).ljust(127,b'x')
                for i,p in enumerate(pubs):
                    p.sendall(pub(b'events.x',bytes([i])+payload)*n)
                data=read(r,147*n*8)
                lanes=data[19::147]
                assert all(lanes.count(i)==n for i in range(8))
                data[19::147]=bytes(n*8)
                assert data==msg(b'events.x',b'\0'+payload)*(n*8)
            elapsed=time.perf_counter()-start
            for p in pubs: barrier(p)
            barrier(r)
            return n*8*count/elapsed
        run(10)
        rates=[run(512) for _ in range(3)]
        print('8 to 1 pub/s median min max',round(statistics.median(rates)),round(min(rates)),round(max(rates)),flush=True)

def rpc():
    with connect() as a, connect() as b:
        barrier(a,sub(b'inbox.*'))
        barrier(b,sub(b'echo'))
        times=[]
        for j in range(1000):
            inbox=f'inbox.{j}'.encode()
            packet=pub(b'echo',b'x'*128,inbox)
            start=time.perf_counter_ns()
            a.sendall(packet)
            assert read(b,len(packet))==msg(b'echo',b'x'*128,inbox)
            b.sendall(pub(inbox,b'x'*128))
            assert read(a,len(inbox)+139)==msg(inbox,b'x'*128)
            times.append((time.perf_counter_ns()-start)/1000)
        times.sort()
        print('RPC us p50 p99',times[500],times[990])

if __name__=='__main__':
    with server():
        print('bytes subscribers pattern mode messages/run pub/s deliveries/s MB/s min_pub/s max_pub/s')
        throughput(128,1)
        if '--quick' not in sys.argv and '--long' not in sys.argv:
            for size in (16,1024,16384,65536): throughput(size,1)
            throughput(128,8)
            throughput(128,1,b'events.*')
            throughput(128,4,queue=True)
            throughput(128,1,b'events.*',mixed=True)
            fanin()
            rpc()
