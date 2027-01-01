import csv, sys
from drivers import mesh, read_stats
import wildcard
wildcard.counter=read_stats
out=csv.writer(sys.stdout)
out.writerow('build,sent,dps,cpu,rss,p99,toB,toC'.split(','))
for stage in ['final','nats']:
 e='nats' if stage=='nats' else 'flow'
 with mesh.cluster(e) as p:
  result=wildcard.trial(e,1,64,2,p)
  assert all(x.poll() is None for x in p)
  out.writerow([stage]+result)
