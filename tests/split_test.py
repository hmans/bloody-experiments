"""Black-box checks for the two native executables and the Bloodstream v1 wire protocol."""
import json
import os
import select
import socket
import struct
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager, ExitStack
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
PORT = int(os.environ.get('GEORDI_PORT', 21860))
DB = PORT + 1
PROXY = PORT + 2
BLOODSTREAM = HERE / 'bin/bloodstream-server'
CLIENT = HERE / 'bin/bloodychat'
LOCAL = HERE / 'bloodychat/bloodychat'


@contextmanager
def process(*args):
    with subprocess.Popen(list(map(str, args)), stdout=subprocess.PIPE) as p:
        try:
            assert select.select([p.stdout], [], [], 6)[0] and p.stdout.readline(), args[0]
            yield p
        finally:
            p.kill()


def dial(port):
    return socket.create_connection(('127.0.0.1', port), timeout=5)


def chat(op, **fields):
    with dial(PORT) as sock:
        sock.sendall(json.dumps(dict(actor='Ada', room='lab', op=op, **fields)).encode()+b'\n')
        return json.loads(sock.makefile('rb').readline())


def recv(sock):
    stream = sock.makefile('rb')
    n, = struct.unpack('!I', stream.read(4))
    return json.loads(stream.read(n))


def rpc(op, **fields):
    data = json.dumps(dict(v=1, op=op, **fields)).encode()
    with dial(DB) as sock:
        sock.sendall(struct.pack('!I', len(data))+data)
        return recv(sock)


def raw(root):
    assert subprocess.run([BLOODSTREAM, root, f"0.0.0.0:{DB}"], capture_output=True, timeout=3).returncode != 0
    with process(BLOODSTREAM, root, DB):
        with dial(DB) as sock:
            sock.sendall(struct.pack('!I', 1048577))
            assert sock.recv(1) == b''
        with dial(DB) as idle:
            idle.sendall(b'\x00')
            assert rpc('info')['head'] == 0
        record = dict(subject='room.a.note', payload='\0'*65536)
        opts = dict(filter='room.a.>', expected=0)
        assert rpc('commit', batch=[record,dict(subject='x', payload='')], **opts)['status']=='invalid'
        assert rpc('info')['head'] == 0
        assert rpc('commit', batch=[record,record], **opts)['head']==2
        assert rpc('commit', batch=[record], **opts)['status']=='conflict'
        assert rpc('commit', batch=[record], filter='room.a.>', expected=2, cursor=1)['status']=='conflict'
        assert rpc('replay',start=2)['records'][0]['payload']==record['payload']
        assert subprocess.run([BLOODSTREAM,root,str(PROXY)], capture_output=True,timeout=3).returncode != 0
    print('Framing, idle timeout, directory lock, scoped atomic writes and conflicts passed')


def subscriptions(root):
    with process(BLOODSTREAM, root, DB), ExitStack() as stack:
        def subscribe(status, head):
            sock = stack.enter_context(dial(DB))
            body = b'{"v":1,"op":"subscribe"}'
            sock.sendall(struct.pack('!I', len(body)) + body)
            ack = recv(sock)
            assert ack['status'] == status and ack['head'] == head
            return sock

        readers = [subscribe('ok', 0) for _ in range(32)]
        subscribe('unavailable', 0)
        batch = [dict(subject='room.a.note', payload='event')] * 2
        assert rpc('commit', filter='room.a.>', batch=batch)['head'] == 2
        assert rpc('commit', filter='room.a.>', batch=batch)['status'] == 'conflict'
        for sock in readers:
            assert sock.recv(8, socket.MSG_WAITALL) == struct.pack('!Q', 2)
        assert not select.select(readers, [], [], .1)[0]
        readers.pop().close()
        fresh = subscribe('ok', 2)
        assert rpc('commit', filter='room.a.>', expected=2, batch=batch)['head'] == 4
        assert fresh.recv(8, socket.MSG_WAITALL) == struct.pack('!Q', 4)
    print('Subscription cap, slot reuse, batch heads and conflict silence passed')


def drop_ack(listener, stop, dropped):
    while not stop.is_set():
        if not select.select([listener],[],[],.1)[0]:
            continue
        with listener.accept()[0] as sock:
            sock.settimeout(4)
            req=recv(sock)
            result=rpc(req.pop('op'), **{k:v for k,v in req.items() if k!='v'})
            if 'batch' in req and req['batch'] and not dropped.is_set():
                assert result['status']=='ok'
                dropped.set()
                continue
            body=json.dumps(result).encode()
            sock.sendall(struct.pack('!I',len(body))+body)


def migration(root):
    with process(LOCAL,root,PORT):
        assert chat('create')['revision']==2
        for i in range(66):
            assert chat('post',id=str(i),expected=i+2,body='🩸 '+str(i))['status']=='ok'
        before=chat('read')
    with process(BLOODSTREAM,root,DB), socket.create_server(('127.0.0.1',PROXY)) as listener:
        assert len(rpc('replay')['records'])==64
        stop=threading.Event()
        dropped=threading.Event()
        proxy=threading.Thread(target=drop_ack,args=(listener,stop,dropped))
        proxy.start()
        try:
            with process(CLIENT,f'127.0.0.1:{PROXY}',PORT) as client:
                assert chat('read')==before
                fields=dict(id='retry',expected=68,body='only once')
                assert chat('post',**fields)['status']=='unavailable'
                assert dropped.is_set()
                assert select.select([client.stdout], [], [], 5)[0]
                for _ in range(60):
                    try:
                        after=chat('read')
                        break
                    except OSError:
                        time.sleep(.05)
                assert after['revision']==69 and len(after['messages'])==67
                assert chat('post',**fields)['status']=='duplicate'
                assert chat('read')==after
        finally:
            stop.set()
            proxy.join(5)
    with process(LOCAL,root,PORT):
        assert chat('read')==after
    print('Embedded to remote and back, multi-page replay and lost acknowledgement passed')


if __name__=='__main__':
    for test in (raw, subscriptions, migration):
        with tempfile.TemporaryDirectory(dir=HERE/'.context') as tmp:
            test(tmp)
