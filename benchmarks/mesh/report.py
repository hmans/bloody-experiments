from statistics import median
import csv
from pathlib import Path
out=['# Bloodflow and NATS Core on a three-node mesh','',Path('method.md').read_text()]
notes=[]
for name,count in [('raw',42),('paced',12),('longer',6),('churn',6)]:
 rows=list(csv.DictReader(open(name+'.csv')))
 assert len(rows)==count
 print(name,sum(int(r['sent']) for r in rows))
 out+=['','## '+dict(longer='Four second check at full load',raw='Full load',paced='100,000 scheduled deliveries per second',churn='Changing interest under full load')[name],'','[Raw samples]('+name+'.csv)','',
 '| Traffic | Broker | Deliveries/s | Range | CPU cores | MiB | p99 ms | p99 range ms |',
 '|---|---|---:|---:|---:|---:|---:|---:|']
 for mode,k in [(1,1),(1,-64),(1,8),(1,32),(1,64),(0,64),(3,64)]:
  for e in ['flow','nats']:
   group=[r for r in rows if (int(r['mode']),int(r['per_lane']),r['engine'])==(mode,k,e)]
   if not group:continue
   assert len(group)==3
   def v(key):return [int(float(r[key])) if key in ['sent','dps','p99_us'] else float(r[key]) for r in group]
   def m(key):return median(v(key))
   label={1:'A → B',3:'A → B or C',0:'A → A'}[mode]+' '+str(32*abs(k))+(' (32 hot)' if k<0 else '')
   line=f"| {label} | {e} | {m('dps'):,} | {min(v('dps')):,}–{max(v('dps')):,} | {m('cpu')/100:.2f} | {m('rss'):.1f} | {m('p99_us')/1000:.3f} | {min(v('p99_us'))/1000:.3f}–{max(v('p99_us'))/1000:.3f} |"
   out.append(line)
   print(line)
   if name=='churn':

    notes.append(f"{e} completed {sum(v('swaps')):.0f} changes across three runs. Median of per-run median and p99 probe times was {m('median_us')/1000:.3f} and {m('tail_us')/1000:.3f} ms.")

out+=['']+notes
Path('RESULTS.md').write_text('\n'.join(out)+'\n')
