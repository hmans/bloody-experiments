"""Stop a disposable Bloodstream build inside choose_group. No fault hooks ship."""
from http.client import HTTPConnection
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import json
import r3_test as t


def build(root, cold=False):
    for name in ('workspace.blood','package.lock'):
        shutil.copy(t.HERE/name,root)
    for name in ('bloodstream','bloodflow','bloodychat','cli','bloodstone'):
        (root/name).mkdir()
        for src in (t.HERE/name).glob('*.blood'):
            shutil.copy(src,root/name)
    group = root/'bloodstream/group.blood'
    code = group.read_text()
    proposal = '    if !propose(mut b, pending.writes)? { return false }'
    assert code.count(proposal)==1
    def hold(stage):
        return '''    if std.sys.Fs.exists("${b.stream.root}/STAGE")? {
        std.sys.Fs.write_durable("${b.stream.root}/paused", std.bytes.of_str("STAGE"), .Stable)?
        std.sys.Clock.sleep(.{ ns: 10000000000 })
    }
'''.replace('STAGE',stage)
    if cold:
        # Instrument the copy only. Stop after majority, after slot read-back,
        # or after publishing the catalog but before local promotion.
        path = root/'bloodstream/cold.blood'
        source = path.read_text().replace('batch: Vec<Write>) -> bool needs { http.Client }',
                                          'batch: Vec<Write>) -> bool needs { http.Client, std.sys.Fs, std.sys.Clock }')
        anchor = '    let bucket = b.stream.bucket'
        publish = '        if swap_catalog(bucket,head,tag)? {'
        assert source.count(anchor)==1 and source.count(publish)==1
        source = source.replace('fails { http.ClientError, Corrupt, std.json.Bad } {\n'+anchor,
                                'fails { std.sys.IoError, http.ClientError, Corrupt, std.json.Bad } {\n'+hold('majority')+anchor,1)
        assert '/majority' in source
        path.write_text(source.replace(publish,hold('before')+publish+'\n'+hold('chosen'),1))
    else:
        group.write_text(code.replace(proposal,hold('before')+proposal+'\n'+hold('chosen')))
    binary = root/'fault-server'
    subprocess.run(['blood','build','bloodstreamcli.server.main','-o',binary],
                   cwd=root,env=dict(os.environ,BLOOD_OFFLINE='1'),check=True)
    return binary


def mid_post(c, direct=False, disaster=False):
    leader = c.leader(0)
    first,second = t.web_seeds(c,leader)
    if direct:
        first = f'127.0.0.1:{leader}'
    print('Initial sender node', 'leader' if direct else 'follower')
    with t.process(t.CLIENT,'web',first,t.PORT), t.process(t.CLIENT,'web',second,t.PORT+4):
        with subprocess.Popen(['node','bloodychat/ui/r3.mjs'],cwd=t.HERE,stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE,text=True,env=dict(os.environ,MID_POST='1')) as test:
            try:
                for head,stage in enumerate(('before','chosen'),4):
                    assert test.stdout.readline().strip()==stage
                    leader = c.leader(head-1)
                    root = c.root/str(leader)
                    (root/stage).touch()
                    test.stdin.write('go\n')
                    test.stdin.flush()
                    start = time.monotonic()
                    while not (root/'paused').exists():
                        assert time.monotonic()-start<5, stage
                        time.sleep(.002)
                    assert (root/'paused').read_text()==stage
                    start = time.monotonic()
                    c.stop(leader)
                    if disaster:
                        c.wipe()
                        c.provision('restore-s3')
                        for p in c.ports:
                            c.start(p)
                    else:
                        (root/stage).unlink()
                        (root/'paused').unlink()
                    assert test.stdout.readline().strip()=='delivered'
                    print(stage,'kill to delivery',round(time.monotonic()-start,3),'s')
                    if not disaster:
                        c.start(leader)
                    new = c.leader(head)
                    assert disaster or new!=leader
                    test.stdin.write('next\n')
                    test.stdin.flush()
                assert test.wait(timeout=12)==0
            finally:
                if test.poll() is None:
                    test.kill()
    # Restart every process to check the persisted history.
    for p in c.ports:
        c.stop(p)
    for p in c.ports:
        c.start(p)
    leader = c.leader(5)
    records = t.rpc(leader,'replay',start=1)['records']
    posts = [json.loads(r['payload']) for r in records if r['subject'].endswith('.posted')]
    assert [p['body'] for p in posts]==['before','chosen']
    assert len({p['id'] for p in posts})==2
    print('Exactly two posts after full restart')


def outage(c):
    def api(op, **fields):
        origin = f'http://127.0.0.1:{t.PORT}'
        conn = HTTPConnection('127.0.0.1',t.PORT,timeout=6)
        try:
            conn.request('POST','/api',json.dumps(dict(op=op,room='lab',actor='Ada',**fields)),
                         {'Origin':origin,'Content-Type':'application/json'})
            response = conn.getresponse()
            body = response.read()
            if response.status==503:
                return 'unavailable'
            assert response.status==200
            return json.loads(body).get('status','read')
        finally:
            conn.close()

    leader = c.leader(0)
    x,y = [p for p in c.ports if p!=leader]
    with t.process(t.CLIENT,'web',f'127.0.0.1:{leader}',t.PORT):
        assert api('create')=='ok'
        c.leader(2)
        c.stop(x)
        c.stop(leader)
        # Allow the web tick to notice the outage before the user posts.
        time.sleep(2)
        fields = dict(expected=2,id='original',body='lost quorum')
        for low,high in [(4,5.9),(0,1)]:
            start = time.monotonic()
            assert api('post',**fields)=='unavailable'
            elapsed = time.monotonic()-start
            print('No quorum, 503 after',round(elapsed,3),'s')
            assert low<=elapsed<high
        c.start(x)
        c.leader(2)
        for _ in range(50):
            if api('read')=='read':
                break
            time.sleep(.05)
        else:
            raise AssertionError('web server did not recover')
        assert api('post',**fields)=='ok'
        assert api('post',**fields)=='duplicate'
        assert api('post',**dict(fields,body='changed'))=='id_reused'
        assert api('post',**dict(fields,id='other'))=='conflict'
        c.leader(3)
        print('Recovery, duplicate recognition, ID reuse and real conflict passed')


if __name__ == '__main__':
    t.run(outage)
    with tempfile.TemporaryDirectory(dir=t.HERE/'.context') as tmp:
        t.BLOODSTREAM = build(Path(tmp))
        t.run(mid_post)
        t.run(lambda c: mid_post(c, direct=True))
