import csv, sys, time
from drivers import mesh, original, dynamic, churn, paced
stages=['final','nats']
out=csv.writer(sys.stdout)
out.writerow('rep,build,test,sent,dps,cpu,rss,p99,toB,toC,swaps,tries,responses,median,tail'.split(','))
def measure(stage,kind,rep):
 e='nats' if stage=='nats' else 'flow'
 with mesh.cluster(e) as p:
  if kind=='churn':
   result=dynamic.trial(e,1,64,3,p,churn.churn)
  else:
   fn=paced.trial if kind=='paced' else original
   fn(e,1,64,.35,p)
   time.sleep(.25)
   result=fn(e,1,64,4 if kind=='long' else 1.65,p)
  assert all(x.poll() is None for x in p)
  out.writerow([rep,stage,kind]+result)
for rep,order in enumerate([stages,stages[::-1],stages]):
 for stage in order:measure(stage,'long',rep)
for t in ('paced','churn'):measure('final',t,0)
