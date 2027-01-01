import mesh as m
from mesh import sp,time,csv,sys,select,stats,P,cluster,sample,counter
def wait(a,b):
 for _ in range(120):
  r=[counter(0,j) for j in (1,2)]
  if [t[0] for t in r]==[a,b]:return [t[1] for t in r]
  time.sleep(.025)
 raise Exception((a,b,r))
def trial(engine,mode,k,duration,procs):
 initial=wait(0,0)
 with sp.Popen(['../opt/wild',engine,str(P),'32',str(mode),str(k),str(duration)],stdin=sp.PIPE,stdout=sp.PIPE) as w:
  try:
   assert select.select([w.stdout],[],[],12)[0] and w.stdout.readline()==b'READY\n'
   n=abs(k)*32
   before=initial if mode==0 else wait(*{0:(0,0),1:(n,0),3:(n//2,n//2)}[mode])
   def use():return [sum(x) for x in zip(*(sample(p.pid) for p in procs))]
   cpu,mem=use()
   w.stdin.write(b'g');w.stdin.flush()
   start=time.monotonic()
   while not select.select([w.stdout],[],[],.025)[0]:
    mem=max(mem,use()[1])
    assert time.monotonic()-start<duration+10
   c,rss=use()
   line=w.stdout.readline().decode().strip()
   assert w.wait(timeout=3)==0,line
   sent,received,wall,p99,_,least=map(float,line.split())
   after=wait(0,0)
   delta=[y-x for x,y in zip(before,after)]
   assert sum(delta)==(sent+32 if mode else 0) and (mode==3 or delta[1]==0), (sent,delta)
   return [int(sent),round(sent/wall),round(100*(c-cpu)/wall,1),round(max(mem,rss),1),int(p99),*delta]
  finally:
   if w.poll() is None:w.kill()
if __name__=='__main__':
 out=csv.writer(sys.stdout)
 out.writerow('rep,engine,mode,per_lane,sent,dps,cpu,rss,p99_us,to_B,to_C'.split(','))
 smoke='--smoke' in sys.argv
 for rep in range(1 if smoke else 3):
  for engine in (['flow','nats'] if rep!=1 else ['nats','flow']):
   with cluster(engine) as procs:
    cases=[(1,1),(1,-64),(1,8),(1,32),(1,64),(0,64),(3,64)]
    for mode,k in cases[rep:]+cases[:rep]:
     if not smoke:trial(engine,mode,k,.35,procs)
     out.writerow([rep,engine,mode,k]+trial(engine,mode,k,.25 if smoke else 1.65,procs))
