import os,subprocess as sp, socket,time,sys,shutil,ctypes as C,csv,select,statistics as stats,json,tempfile,struct,contextlib,http.client
from pathlib import Path
os.chdir(Path(__file__).resolve().parent)
P=int(os.environ.get('GEORDI_PORT',21860))+1
ports=[P+i for i in range(3)]
exe='../../bin/bloodstream-server'
sys.path.insert(0,'../../bloodflow')
import bench as b
lib=C.CDLL('/usr/lib/libproc.dylib',use_errno=True)
ratio=(C.c_uint32*2)()
assert C.CDLL(None).mach_timebase_info(ratio)==0
print('timebase',*ratio,file=sys.stderr)
def sample(pid):
    a=(C.c_uint64*12)()
    assert lib.proc_pidinfo(pid,4,0,a,96)==96,C.get_errno()
    return (a[2]+a[3])*ratio[0]/ratio[1]/1e9,a[1]/1048576
def dial(i):
 s=socket.create_connection(('127.0.0.1',ports[i]),timeout=6)
 s.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
 if not flow:
  while b.read(s,1)!=b'\n': pass
  s.sendall(b'CONNECT {"verbose":false}\r\n')
 return s
def route(i):
 c=http.client.HTTPConnection('127.0.0.1',P+6+i,timeout=2)
 c.request('GET','/routez?subs=1')
 d=json.load(c.getresponse())
 c.close()
 return d
def counter(i,j):
 if flow:
  with dial(i) as s:
   s.sendall(b.frame(16,sid=j+1))
   n,op,a,z,k=struct.unpack('!IBBBI',b.read(s,11))
   assert op==17 and k
   return k-1,int(b.read(s,a)),int(b.read(s,z))
 r=[x for x in route(i)['routes'] if x['remote_name']==f'm{j}']
 assert r
 return sum(len([t for t in x.get('subscriptions_list',[]) if t.startswith('events.')]) for x in r),sum(x['out_msgs'] for x in r),sum(x['in_msgs'] for x in r)
@contextlib.contextmanager
def cluster(engine):
 global flow
 flow=engine=='flow'
 with tempfile.TemporaryDirectory(dir='.') as tmp,contextlib.ExitStack() as stack:
  procs=[]
  for i,p in enumerate(ports):
   if flow:
    root=Path(tmp)/str(i);root.mkdir()
    args=[root,str(p),','.join(map(str,ports))]
    sp.run([exe,'init',*args],check=True,stdout=sp.DEVNULL)
    cmd=[exe,'r3',*args]
   else:
    conf=Path(tmp)/f'm{i}.conf'
    routes=','.join(f'"nats://127.0.0.1:{P+3+j}"' for j in range(3) if j!=i)
    conf.write_text(f'no_sys_acc: true\nserver_name: m{i}\nlisten: "127.0.0.1:{p}"\nhttp: "127.0.0.1:{P+6+i}"\ncluster {{ name: scale, listen: "127.0.0.1:{P+3+i}", routes: [{routes}] }}\n')
    cmd=['nats-server','-c',conf]
   proc=sp.Popen(cmd,stdout=sp.DEVNULL,stderr=stack.enter_context(open(f'{engine}{i}.log','a')))
   procs.append(proc)
   stack.callback(proc.wait);stack.callback(proc.terminate)
  for _ in range(100):
   assert all(x.poll()==None for x in procs)
   try:
    for i in range(3):
     for j in range(3):
      if i!=j:counter(i,j)
    break
   except (AssertionError,OSError):time.sleep(.07)
  else:raise Exception('no mesh')
  yield procs
if __name__=='__main__':
 with cluster('nats'):
  with dial(1) as s:
   s.sendall(b'SUB events.a 1\r\n')
   time.sleep(.2)
   print(str(route(0)['routes'][0])[:500],counter(0,1))
 with cluster('flow'): print(counter(0,1))
