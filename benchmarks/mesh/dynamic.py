import mesh as m
from mesh import sp,time,csv,sys,select,stats,P,cluster,sample,counter
def wait(a,b):
 for _ in range(120):
  r=[counter(0,j) for j in (1,2)]
  if [t[0] for t in r]==[a,b]:return [t[1] for t in r]
  time.sleep(.025)
 raise Exception((a,b,r))
def trial(engine,mode,k,duration,procs,work=None):
 initial=wait(0,0)
 with sp.Popen(['./load',engine,str(P),'32',str(mode),str(k),str(duration)],stdin=sp.PIPE,stdout=sp.PIPE) as w:
  try:
   assert select.select([w.stdout],[],[],12)[0] and w.stdout.readline()==b'READY\n'
   n=abs(k)*32
   before=initial if mode==0 else wait(*{0:(0,0),1:(n,0),3:(n//2,n//2)}[mode])
   def use():return [sum(x) for x in zip(*(sample(p.pid) for p in procs))]
   cpu,mem=use()
   w.stdin.write(b'g');w.stdin.flush()
   start=time.monotonic()
   extra=[]
   if work:
    import concurrent.futures
    pool=concurrent.futures.ThreadPoolExecutor(1)
    job=pool.submit(work,w.stdout)
   while not select.select([w.stdout],[],[],.025)[0]:
    mem=max(mem,use()[1])
    assert time.monotonic()-start<duration+10
   c,rss=use()
   if work:
    extra=job.result(timeout=12)
    pool.shutdown()
   line=w.stdout.readline().decode().strip()
   assert w.wait(timeout=3)==0,line
   sent,received,wall,p99,_,least=map(float,line.split())
   after=wait(0,0)
   delta=[y-x for x,y in zip(before,after)]
   assert delta[0]==sent+32 and (extra[2]<=delta[1]<=extra[1] if work else delta[1]==0), (sent,delta)
   return [int(sent),round(sent/wall),round(100*(c-cpu)/wall,1),round(max(mem,rss),1),int(p99),*delta]+extra
  finally:
   if w.poll() is None:w.kill()
