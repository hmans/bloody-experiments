"""One publisher, one or more verified subscribers. All modes share the driver."""
from combined import b,combined
from mesh_test import dial,stats,wait,run,rpc
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor
import statistics,time,sys,struct

def transfer(port,targets,peers=(),duration=1):
    with ExitStack() as stack:
        receivers=[stack.enter_context(dial(t)) for t in targets]
        for s in receivers: b.barrier(s,b.sub(b'events.x'))
        sender=stack.enter_context(dial(port))
        b.barrier(sender)
        initial={i:wait(sender,i,int(p in targets))[1] for i,p in enumerate(peers,1) if p!=port}
        n=3566
        payload=[struct.pack('!Q',i).ljust(128,b'x') for i in range(n)]
        tx,rx=[bytearray(b''.join(fn(b'events.x',item) for item in payload)) for fn in (b.pub,b.msg)]
        def sample(seconds):
            start=time.perf_counter()
            count=0
            while time.perf_counter()-start < seconds:
                tag=struct.pack('!Q',count+n)
                tx[19:27]=rx[19:27]=tag
                sender.sendall(tx)
                for s in receivers: assert b.read(s,len(rx))==rx
                count+=n
            elapsed=time.perf_counter()-start
            b.barrier(sender)
            for s in receivers: b.barrier(s)
            return count, count/elapsed
        sent,_=sample(1)
        rates=[]
        for _ in range(3):
            count,rate=sample(duration)
            rates.append(rate)
            sent+=count
        for i,p in enumerate(peers,1):
            if p!=port:
                current=stats(sender,i)
                assert current[0]==int(p in targets)
                assert current[1]-initial[i]==(sent if p in targets else 0),current
        print('pub/s',*(round(x) for x in rates),'median',round(statistics.median(rates)),
              'delivery/s',round(len(targets)*statistics.median(rates)),flush=True)

def mesh(c,offset):
    leader=c.leader(0)
    peer=next(p for p in c.ports if p!=leader)
    cases=[('mesh-local',[leader]),('remote',[peer]),('all',c.ports)]
    for label,targets in cases[offset:]+cases[:offset]:
        print(label,end=' ',flush=True)
        transfer(leader,targets,c.ports)
        with dial(leader) as p:
            for i,node in enumerate(c.ports,1):
                if node!=leader: wait(p,i,0)

def stress(c):
    leader=c.leader(0)
    follower=next(p for p in c.ports if p!=leader)
    ballot=rpc(leader,'status')['ballot']
    def write(seq):
        start=time.perf_counter()
        ack=rpc(leader,'commit',filter='bench',expected=seq,batch=[dict(subject='bench',payload='x'*128)])
        assert ack['status']=='ok' and ack['head']==seq+1
        return (time.perf_counter()-start)*1000
    def report(label,times):
        print(label,len(times),'acks, p50 p99 ms',round(statistics.median(times),2),round(sorted(times)[int(.99*len(times))],2),flush=True)
    report('idle',[write(i) for i in range(200)])
    with ThreadPoolExecutor(1) as pool:
        src,dest=(follower,leader) if "--reverse" in sys.argv else (leader,follower)
        job=pool.submit(transfer,src,[dest],c.ports,20)
        times=[]
        while not job.done(): times.append(write(200+len(times)))
        job.result()
    report('busy',times)
    assert c.leader(200+len(times))==leader and rpc(leader,'status')['ballot']==ballot
    print('Stable ballot, all writes acknowledged')

if __name__=='__main__':
    if '--stress' in sys.argv: run(stress)
    else:
        cases=['standalone','combined']
        for i in range(3):
            for case in cases[i%2:]+cases[:i%2]:
                print(case,end=' ',flush=True)
                with (combined() if case=='combined' else b.server()):
                    transfer(b.PORT,[b.PORT])
        for i in range(3): run(lambda c: mesh(c,i))
