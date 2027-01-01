"""Indexed delivery against a scan oracle, and weighted cross-node queues."""
import random
from mesh_test import dial,barrier,sub,msg,pub,read,frame,wait,stats,run,ExitStack

def matches(pattern,subject):
    tokens=subject.split(b'.')
    pat=pattern.split(b'.')
    for j,k in enumerate(pat):
        if j>=len(tokens):return False
        if k==b'>':return True
        if k not in (b'*',tokens[j]):return False
    return len(pat)==len(tokens)

def differential(port):
    rng=random.Random(274)
    patterns=[b'a',b'a.b',b'a.b.c',b'x.b',b'a.c',b'y']
    pool=patterns+[b'a.*',b'*.b',b'a.>',b'>',b'*.b.*',b'x.*',b'*']
    with dial(port) as s:
        active={}
        for sid in range(1,501):
            if active and (len(active)>24 or rng.randrange(2)):
                gone=rng.choice(list(active))
                del active[gone]
                s.sendall(frame(3,sid=gone))
            else:
                pat=rng.choice(pool)
                active[sid]=pat
                s.sendall(sub(pat,sid=sid))
            for name in (rng.choice(patterns),b'a.b',b'a.b'):
                s.sendall(pub(name))
                size=len(msg(name))
                expected=sorted(msg(name,sid=k) for k,v in active.items() if matches(v,name))
                assert sorted(read(s,size) for _ in expected)==expected
                barrier(s)
    print('500 edits with overlapping wildcard and exact subscriptions passed')

def check(c):
    c.leader(0)
    differential(c.ports[0])
    for op in (0,1,3,4):
        with dial(c.ports[0]) as client:
            barrier(client)
            client.sendall(frame(op,b'bad',sid=7)+frame(4))
            try:assert client.recv(1)==b''
            except ConnectionResetError:pass
    with ExitStack() as stack:
        senders=[stack.enter_context(dial(p)) for p in c.ports]
        for s in senders:barrier(s)
        clients=[]
        for i,count in enumerate([1,2,5]):
            for j in range(count):
                s=stack.enter_context(dial(c.ports[i]))
                barrier(s,sub(b'task',b'q')+sub(b'plain',sid=2))
                clients.append(s)
        for i,s in enumerate(senders):
            for j in range(3):
                if i!=j:wait(s,j+1,2)
        import time
        time.sleep(.15)
        for source in senders:
            source.sendall(b''.join(pub(b'task',bytes([k])) for k in range(80)))
            seen=[]
            for dest in clients:
                data=read(dest,160)
                seen.extend(data[15::16])
                barrier(dest)
            assert sorted(seen)==list(range(80))
        assert stats(senders[0],3)[0]==2
        before=stats(senders[0],3)[1]
        barrier(senders[0],pub(b'plain'))
        for dest in clients:assert read(dest,16)==msg(b'plain',sid=2)
        assert stats(senders[0],3)[1]==before+1
        print('1:2:5 queue weights and one plain frame per interested peer passed')

if __name__=='__main__':run(check)
