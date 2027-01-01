from statistics import median
import csv
rows=list(csv.DictReader(open('raw.csv')))
s=['<svg xmlns="http://www.w3.org/2000/svg" width="900" height="445" viewBox="0 0 900 445"><rect width="900" height="445" fill="#fafaf8"/>']
def label(x,y,t,z=16,c='#172631',bold=450):
 s.append(f'<text x="{x}" y="{y}" font-family="system-ui,sans-serif" font-weight="{bold}" font-size="{z}" fill="{c}">{t}</text>')
label(30,40,'Throughput as the number of subjects grows',26,bold=700)
label(30,70,'32 publishers on A, 32 subscribers on B   ·   Million deliveries/s   ·   Median of three trials')
for i,(k,title) in enumerate([(-64,'2,048 · 32 active'),(1,'32 active'),(8,'256 active'),(32,'1,024 active'),(64,'2,048 active')]):
 y=114+i*61
 label(30,y+14,title,17)
 for j,(e,color) in enumerate([('flow','#b52e47'),('nats','#10639c')]):
  val=median(int(r['dps']) for r in rows if r['engine']==e and r['mode']=='1' and int(r['per_lane'])==k)/1e6
  w=val*88
  s.append(f'<rect x="215" y="{y-11+21*j}" width="{w}" height="15" fill="{color}"/>')
  label(223+w,y+2+j*21,f'{val:.3f}',15,color,600)
label(215,425,'Bloodflow',16,'#b52e47',700)
label(337,425,'NATS Core',16,'#10639c',700)
label(505,425,'128-byte messages · 3 local nodes',15)
open('subjects.svg','w').write(''.join(s)+'</svg>')
