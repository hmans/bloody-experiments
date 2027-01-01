import mesh as m
from mesh import b,dial,select,time,struct,csv,sys,counter,cluster,contextlib
from dynamic import trial
def topic(n):return f'events.churn.{n:08}'.encode()
def send(s,t):
 s.sendall(b.pub(t,b'x') if m.flow else b'PUB '+t+b' 1\r\nx\r\n')
def recv(s):
 if m.flow:
  n,op,a,z,k=struct.unpack('!IBBBI',b.read(s,11))
  assert op==5 and k==32 and n==8+a
  t=bytes(b.read(s,a))
  assert b.read(s,1)==b'x'
 else:
  line=b''
  while not line.endswith(b'\r\n'):line+=b.read(s,1)
  if line==b'PING\r\n':
   s.sendall(b'PONG\r\n')
   return 0
  assert line.startswith(b'MSG '),line
  op,t,k,size=line.split()
  assert (op,k,size)==(b'MSG',b'32',b'1') and b.read(s,3)==b'x\r\n'
 return int(t.split(b'.')[-1])
def change(n,active):
 buf=b''
 for i in range(1,33):
  sid=str(i).encode()
  if n>1:buf+=b.frame(3,sid=i) if m.flow else b'UNSUB '+sid+b'\r\n'
  if active:
   t=topic(n*32+i)
   buf+=b.sub(t,sid=i) if m.flow else b'SUB '+t+b' '+sid+b'\r\n'
 return buf
def churn(driver):
 with dial(0) as pub,dial(2) as sub:
  if m.flow:b.barrier(pub);b.barrier(sub)
  n=0;tries=0;lat=[];received=0
  until=time.monotonic()+12
  while not select.select([driver],[],[],0)[0]:
   n+=1
   buf=change(n,True)
   begin=time.monotonic()
   sub.sendall(buf)
   while True:
    assert time.monotonic()<until
    send(pub,topic(n*32+32));tries+=1
    if select.select([sub],[],[],.001)[0]:
     got=recv(sub);received+=int(got>0)
     if got==n*32+32:break
     assert got<n*32+32
   lat.append(round((time.monotonic()-begin)*1e6))
   time.sleep(max(0,.01-(time.monotonic()-begin)))
  sub.sendall(change(n+1,False))
  for _ in range(200):
   if counter(0,2)[0]==0:break
   time.sleep(.005)
  else:raise AssertionError
  previous=counter(0,2)[1]
  for i in range(1,n+1):send(pub,topic(i*32+32))
  if m.flow:b.barrier(pub)
  else:
   pub.sendall(b'PING\r\n')
   while True:
    line=b.read(pub,6)
    if line==b'PONG\r\n':break
    assert line==b'PING\r\n',line
    pub.sendall(b'PONG\r\n')
  assert counter(0,2)[1]==previous
  lat.sort()
  return [n,tries,received,lat[len(lat)//2],lat[(99*len(lat)-1)//100]]
if __name__=='__main__':
 out=csv.writer(sys.stdout)
 out.writerow('rep,engine,mode,per_lane,sent,dps,cpu,rss,p99_us,to_B,to_C,swaps,tries,responses,median_us,tail_us'.split(','))
 for rep in range(3):
  for engine in (['flow','nats'] if rep!=1 else ['nats','flow']):
   with cluster(engine) as procs:
    trial(engine,1,64,.4,procs)
    out.writerow([rep,engine,1,64]+trial(engine,1,64,3,procs,churn))
