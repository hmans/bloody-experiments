"""Integration with real Bloodstream nodes. Assert interest and data-plane counters."""
from combined import b,combined
from r3_test import run,rpc
from contextlib import ExitStack
import time, socket, struct, signal, json
from bench import barrier,read,frame,pub,msg,sub,ping,pong

def dial(port):
    s=socket.create_connection(('127.0.0.1',port),timeout=5)
    s.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
    return s

def stats(s,node):
    s.sendall(frame(16,sid=node))
    n,op,a,b,count=struct.unpack('!IBBBI',read(s,11))
    assert n==7+a+b and op==17
    return count-1,int(read(s,a)),int(read(s,b))

def wait(s,node,count):
    until=time.monotonic()+7
    while time.monotonic()<until:
        row=stats(s,node)
        if row[0]==count: return row
        time.sleep(.02)
    raise AssertionError((node,count,row))

def check(c):
    leader=c.leader(0)
    a,d,e=c.ports
    with ExitStack() as stack:
        p,x,y=[stack.enter_context(dial(port)) for port in c.ports]
        wait(p,2,0)
        wait(p,3,0)
        wait(x,3,0)
        barrier(x,sub(b'a.*')+sub(b'a.>',sid=2))
        wait(p,2,2)
        barrier(p,pub(b'a.b')+pub(b'none'))
        assert read(x,28)==msg(b'a.b')+msg(b'a.b',sid=2)
        assert stats(p,2)[1]==1 and stats(p,3)[1]==0
        assert stats(x,3)[1]==0
        barrier(x,frame(3,sid=1)+frame(3,sid=2))
        wait(p,2,0)
        barrier(p,pub(b'a.b'))
        assert stats(p,2)[1]==1
        with dial(d) as second:
            barrier(second,sub(b'w'))
            barrier(x,sub(b'w'))
            wait(p,2,1)
        wait(p,2,1)
        barrier(p,pub(b'w'))
        assert read(x,12)==msg(b'w')
        barrier(x,frame(3,sid=1))
        wait(p,2,0)
        print('Overlapping wildcards, interest withdrawal, peer counters and no echo passed')
        for s in (x,y): barrier(s,sub(b'job',b'workers'))
        wait(p,2,1)
        wait(p,3,1)
        p.sendall(pub(b'job')*2)
        assert read(x,14)==read(y,14)==msg(b'job')
        barrier(p,sub(b'job',b'workers'))
        p.sendall(b''.join(pub(b'job',bytes([i])) for i in range(60)))
        seen=[]
        for s in (p,x,y):
            buf=read(s,15*20)
            seen.extend(buf[14::15])
            barrier(s,frame(3,sid=1))
        assert sorted(seen)==list(range(60))
        wait(p,3,0)
        barrier(y,sub(b'echo',sid=2))
        wait(p,3,1)
        barrier(p,sub(b'inbox.*'))
        p.sendall(pub(b'echo',b'hello',b'inbox.1'))
        expected=msg(b'echo',b'hello',b'inbox.1',2)
        assert read(y,len(expected))==expected
        y.sendall(pub(b'inbox.1',b'ok'))
        assert read(p,20)==msg(b'inbox.1',b'ok')
        print('Queue selection across all three nodes and cross-node RPC passed')
        c.nodes[e].send_signal(signal.SIGSTOP)
        wait(p,3,-1)
        c.nodes[e].send_signal(signal.SIGCONT)
        wait(p,3,1)
        barrier(p,pub(b'echo'))
        assert read(y,15)==msg(b'echo',sid=2)
        c.nodes[a].send_signal(signal.SIGSTOP)
        wait(y,1,-1)
        barrier(y,sub(b'changed',sid=3))
        c.nodes[a].send_signal(signal.SIGCONT)
        wait(p,3,2)
        barrier(p,pub(b'changed'))
        assert read(y,18)==msg(b'changed',sid=3)
        print('Frozen peer expired, reconnected and restored interest')
        c.stop(d)
        wait(p,2,-1)
        barrier(p,sub(b'new',sid=2))
        c.start(d)
        wait(p,2,0)
        with dial(d) as new:
            wait(new,1,2)
            barrier(new,pub(b'new'))
            assert read(p,14)==msg(b'new',sid=2)
        c.stop(e)
        c.stop(d)
        assert rpc(a,'info')['status']=='unavailable'
        p.sendall(pub(b'new'))
        assert read(p,14)==msg(b'new',sid=2)
        print('Restart resync and local delivery without quorum passed')

def split():
    with combined():
        for k in range(1,6):
            with dial(b.PORT) as s:
                s.sendall(ping[:k]); time.sleep(.002); s.sendall(ping[k:])
                assert read(s,11)==pong
            with dial(b.PORT) as s:
                data=b'{"v":1,"op":"info"}'
                data=struct.pack('!I',len(data))+data
                s.sendall(data[:k]); time.sleep(.002); s.sendall(data[k:])
                assert json.loads(read(s,struct.unpack('!I',read(s,4))[0]))['head']==0
        with ExitStack() as stack:
            for _ in range(64): barrier(stack.enter_context(dial(b.PORT)))
            assert rpc(b.PORT,'info')['status']=='ok'
        print('Shared listener fragmentation and independent stream capacity passed')

def failure():
    from pathlib import Path
    with combined() as proc:
        root=Path(proc.args[1])
        with dial(b.PORT) as s:
            barrier(s)
            # Replace only the scratch WAL with a directory so rename fails.
            wal=root/'1.wal'
            wal.rename(root/'old')
            wal.mkdir()
            try: rpc(b.PORT,'commit',filter='x',expected=0,batch=[dict(subject='x',payload='x')])
            except (EOFError,AssertionError,ConnectionError,struct.error): pass
            assert proc.wait(timeout=3)!=0
            assert s.recv(1)==b''
    print('Fatal Bloodstream error stops Bloodflow')

if __name__=='__main__':
    split()
    failure()
    run(check)
