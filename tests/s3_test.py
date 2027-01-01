"""Loopback S3 disaster recovery with three separate Bloodstream processes."""
import json
import socket
import struct
import sys
import post_test
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import statistics
import subprocess
import tempfile
import time

from bloodstream import demo
from r3_test import Cluster, BLOODSTREAM, HERE, CLIENT, PORT, rpc, process, web_seeds

S3 = PORT+5
demo.URL = f'http://127.0.0.1:{S3}'


class Cold(Cluster):
    def __init__(self,root,name):
        super().__init__(root)
        self.binary = BLOODSTREAM
        self.prefix = f'{demo.URL}/{demo.BUCKET}/{name}'

    def provision(self,op='init-s3',success=True):
        result = subprocess.run([BLOODSTREAM,op,self.root,self.group,self.prefix],
                                capture_output=True,timeout=20)
        assert (result.returncode==0)==success,(op,result.stderr)
        if not success:
            assert not list(self.root.iterdir())

    def start(self,p):
        self.nodes[p]=subprocess.Popen([self.binary,'r3',self.root/str(p),str(p),self.group,self.prefix],
                                      stdout=subprocess.DEVNULL)

    def boot(self,head):
        for p in self.ports:
            self.start(p)
        return self.leader(head)

    def wipe(self):
        self.close()
        for p in self.ports:
            shutil.rmtree(self.root/str(p))
        assert not list(self.root.iterdir())


def write(p,n):
    ack = rpc(p,'commit',filter='bench',expected=n,batch=[dict(subject='bench',payload=str(n))])
    assert ack['status']=='ok' and ack['head']==n+1,ack


def storage(c,s3):
    c.provision()
    p=c.boot(0)
    write(p,0)
    c.wipe()
    c.provision('restore-s3')
    p=c.boot(1)
    assert rpc(p,'replay')['records']==[dict(sequence=1,subject='bench',payload='0')]
    print('First acknowledgement survived total disk loss')
    times=[]
    for i in range(1,41):
        start=time.monotonic()
        write(p,i)
        times.append((time.monotonic()-start)*1000)
    print('40 commits median %.2f ms p95 %.2f ms'%(statistics.median(times),sorted(times)[37]))
    key='storage/r3-head.json'
    assert s3.head_object(Bucket=demo.BUCKET,Key=key)['ContentLength']<512
    c.leader(41)
    c.stop(p)
    new=c.leader(41)
    write(new,41)
    c.start(p)
    c.leader(42)
    assert not list(c.root.rglob('*.seg')) and not list(c.root.rglob('*.wal'))
    c.wipe()
    c.provision('restore-s3')
    p=c.boot(42)
    assert [r['payload'] for r in rpc(p,'replay')['records']]==[str(i) for i in range(42)]
    print('Cold replay, election, rejoin and second recovery passed')


def run(fn):
    server=demo.ThreadedMotoServer(ip_address='127.0.0.1',port=S3,verbose=False)
    server.start()
    try:
        s3=demo.setup()
        with tempfile.TemporaryDirectory(dir=HERE/'.context') as tmp:
            c=Cold(tmp,fn.__name__)
            try:
                fn(c,s3)
            finally:
                c.close()
    finally:
        server.stop()


def overflow(c,s3):
    c.provision()
    p=c.boot(0)
    def commit(pattern, expected, *names):
        return rpc(p,'commit', filter=pattern, expected=expected,
                   batch=[dict(subject=n,payload=n) for n in names])

    def conflict(pattern, name, actual):
        reply=commit(pattern,0,name)
        assert reply['status']=='conflict' and reply['actual']==actual,reply

    # Use distinct prefixes to check wildcard maxima after reverse recovery.
    for i in range(33):
        names=[f'{"first" if i==0 else "rest"}.{128*i+j}' for j in range(128)]
        ack=commit('>',128*i,*names)
        assert ack['status']=='ok' and ack['head']==128*(i+1),ack
    conflict('rest.4096','rest.4096',4097)
    conflict('rest.*','rest.4096',4224)
    conflict('>','rest.4096',4224)
    assert commit('rest.4096',4097,'rest.4096')['head']==4225
    conflict('rest.>','rest.4096',4225)
    assert rpc(p,'replay',start=4223)['records']==[
        dict(sequence=i,subject=f'rest.{n}',payload=f'rest.{n}')
        for i,n in [(4223,4222),(4224,4223),(4225,4096)]]
    c.wipe()
    c.provision('restore-s3')
    p=c.boot(4225)
    conflict('first.0','first.0',1)
    conflict('first.>','first.0',128)
    conflict('rest.4096','rest.4096',4225)
    assert rpc(p,'replay',start=128)['records'][1]['subject']=='rest.128'
    key=s3.list_objects_v2(Bucket=demo.BUCKET,Prefix='overflow/slots/1-')['Contents'][0]['Key']
    data=s3.get_object(Bucket=demo.BUCKET,Key=key)['Body'].read()
    s3.delete_object(Bucket=demo.BUCKET,Key=key)
    conflict('first.0','first.0',1)  # Subject comparisons need no object reads.
    assert rpc(p,'replay',start=1)['status']=='unavailable'
    s3.put_object(Bucket=demo.BUCKET,Key=key,Body=data)
    assert commit('first.*',128,'first.0')['status']=='ok'
    assert commit('new',0,'new')['status']=='ok'
    conflict('first.0','first.0',4226)
    assert rpc(p,'replay',start=4228)['records']==[]
    # A bad directory must never cause a successful empty or shifted page.
    with (c.root/str(p)/'subjects.idx').open('r+b') as f:
        f.write(b'\xff')
    assert commit('first.*',4226,'first.0')['status']=='unavailable'
    assert commit('rest.4096',4225,'rest.4096')['status']=='unavailable'
    index=c.root/str(p)/'slots.idx'
    with index.open('r+b') as f:
        f.write(b'\xff')
    assert rpc(p,'replay',start=1)['status']=='unavailable'
    c.close()
    p=c.boot(4227)
    assert rpc(p,'replay',start=1)['records'][0]['subject']=='first.0'
    conflict('first.0','first.0',4226)
    print('Exact and wildcard expectations survived overflow, missing data and restore')


def faults(c,s3):
    c.provision()
    p=c.boot(0)
    bucket=demo.BUCKET
    # Prevent any anonymous S3 access, without erasing the in-memory bucket.
    policy=s3.get_bucket_policy(Bucket=bucket)['Policy']
    s3.delete_bucket_policy(Bucket=bucket)
    try:
        try:
            rpc(p,'commit',filter='bench',expected=0,batch=[dict(subject='bench',payload='0')])
        except (ConnectionResetError,struct.error):
            pass
        else:
            raise AssertionError('no reply allowed after the uncertain write')
        assert all(r['head']==0 for r in c.status().values())
    finally:
        s3.put_bucket_policy(Bucket=bucket,Policy=policy)
    p=c.leader(1)
    write(p,1)
    write(p,2)
    c.leader(3)
    c.close()
    old=(c.root/str(p)/'r3.json').read_bytes()
    c.wipe()
    c.provision('init-s3',False)
    head='faults/r3-head.json'
    def get(key):
        return s3.get_object(Bucket=bucket,Key=key)['Body'].read()
    original=get(head)
    middle=s3.list_objects_v2(Bucket=bucket,Prefix='faults/slots/2-')['Contents'][0]['Key']
    for key in (middle,head):
        body=get(key)
        for delete in (True,False):
            if delete:
                s3.delete_object(Bucket=bucket,Key=key)
            else:
                s3.put_object(Bucket=bucket,Key=key,Body=body[:-1]+bytes([body[-1]^1]))
            c.provision('restore-s3',False)
            s3.put_object(Bucket=bucket,Key=key,Body=body)
            assert get(head)==original
    c.provision('restore-s3')
    assert get(head)!=original
    vote=c.root/str(p)/'r3.json'
    fresh=vote.read_bytes()
    vote.write_bytes(old)
    proc=subprocess.run([BLOODSTREAM,'r3',vote.parent,str(p),c.group,c.prefix],capture_output=True,timeout=4)
    assert proc.returncode!=0
    vote.write_bytes(fresh)
    leader=c.boot(3)
    assert rpc(leader,'archive')['status']=='invalid'
    assert [r['payload'] for r in rpc(leader,'replay')['records']]==['0','1','2']
    print('S3 denial, pending vote recovery, missing and corrupt data, stale voter refusal passed')


def fenced(c,s3):
    # Deliberately leave the old processes alive in this isolated test.
    c.provision()
    p=c.boot(0)
    write(p,0)
    c.leader(1)
    with tempfile.TemporaryDirectory(dir=HERE/'.context') as tmp:
        replacement=Cold(tmp,'fenced')
        replacement.provision('restore-s3')
        def current_head():
            return s3.get_object(Bucket=demo.BUCKET,Key='fenced/r3-head.json')['Body'].read()
        expected=current_head()
        try:
            rpc(p,'commit',filter='bench',expected=1,batch=[dict(subject='bench',payload='old')])
        except (ConnectionResetError,struct.error):
            pass
        else:
            raise AssertionError('old generation replied')
        assert c.nodes[p].wait(timeout=4)!=0
        c.close()
        assert current_head()==expected
        try:
            new=replacement.boot(1)
            write(new,1)
            assert [r['payload'] for r in rpc(new,'replay')['records']]==['0','1']
        finally:
            replacement.close()
    print('Old leader stopped on generation mismatch without advancing S3')


def interrupted(c,s3):
    c.provision()
    c.binary=fault_server
    leader=c.boot(0)
    for i,stage in enumerate(('majority','before','chosen')):
        root=c.root/str(leader)
        (root/stage).touch()
        with ThreadPoolExecutor(1) as pool:
            result=pool.submit(write,leader,i)
            limit=time.monotonic()+3
            while not (root/'paused').exists():
                assert time.monotonic()<limit
                time.sleep(.002)
            assert (root/'paused').read_text()==stage
            c.stop(leader)
            assert isinstance(result.exception(),(ConnectionResetError,struct.error))
        (root/stage).unlink()
        (root/'paused').unlink()
        new=c.leader(i+1)
        c.start(leader)
        assert c.leader(i+1)==new
        leader=new
        assert [r['payload'] for r in rpc(new,'replay')['records']]==[str(n) for n in range(i+1)]
    print('Leader loss after majority, object read-back and head update recovered one copy each')


def chat(c,s3):
    c.provision()
    c.binary=fault_server
    c.boot(0)
    post_test.mid_post(c,disaster=True)
    # Destroy the disks a third time with both chat projections gone.
    c.wipe()
    c.binary=BLOODSTREAM
    c.provision('restore-s3')
    leader=c.boot(5)
    with process(CLIENT, web_seeds(c,leader)[0],PORT):
        def command(op,**fields):
            with socket.create_connection(('127.0.0.1',PORT),timeout=5) as conn:
                cmd=dict(actor='Ada',room='general',op=op,**fields)
                conn.sendall(json.dumps(cmd).encode()+b'\n')
                return json.loads(conn.makefile('rb').readline())
        room=command('read')
        assert room['members']==['Ada','Lin'] and room['revision']==5
        assert [m['body'] for m in room['messages']]==['before','chosen']
        assert command('post',expected=3,id=room['messages'][0]['id'],body='before')['status']=='duplicate'
        assert command('post',expected=5,id='next',body='still here')['revision']==6
        c.leader(6)
    print('Two live browsers survived two complete wipes. Fresh BloodyChat replayed from S3 and continued at 6')


def bench(c,s3):
    from r3_test import bench as measure
    print('Local R3, 200 sequential 128-byte commits')
    for p in c.ports:
        Cluster.start(c,p,True)
    measure(c.leader(0))
    c.wipe()
    print('R3 with loopback Moto, 200 sequential 128-byte commits')
    c.provision()
    measure(c.boot(0))
    c.wipe()
    start=time.monotonic()
    c.provision('restore-s3')
    c.boot(200)
    print('Wipe to quorum at event 200, %.2f s'%(time.monotonic()-start))


if __name__=='__main__':
    if '--bench' in sys.argv:
        run(bench)
        sys.exit(0)
    run(storage)
    run(overflow)
    run(faults)
    run(fenced)
    with tempfile.TemporaryDirectory(dir=HERE/'.context') as tmp:
        fault_server=post_test.build(Path(tmp),cold=True)
        run(interrupted)
        run(chat)
