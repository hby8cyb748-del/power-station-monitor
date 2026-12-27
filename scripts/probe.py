import gzip, io, json, re, sys, time, urllib.parse, urllib.request, zipfile, collections
UA={'User-Agent':'power-station-monitor (github.com/hby8cyb748-del/power-station-monitor)','Accept-Encoding':'gzip'}
out=open(sys.argv[1],'w')
def say(*a): print(*a,file=out); print(*a)
def get(u):
    with urllib.request.urlopen(urllib.request.Request(u,headers=UA),timeout=90) as r:
        b=r.read(); return gzip.decompress(b) if r.headers.get('Content-Encoding')=='gzip' else b
def rows(b):
    z=zipfile.ZipFile(io.BytesIO(b)); head=None; r=[]
    import csv
    for line in csv.reader(io.TextIOWrapper(z.open(z.namelist()[0]),'utf-8','replace')):
        if line and line[0]=='I': head=line
        elif line and line[0]=='D': r.append(dict(zip(head[4:],line[4:])))
    return head,r
base='https://www.nemweb.com.au/Data_Archive/Wholesale_Electricity/MMSDM/2026/MMSDM_2026_11/MMSDM_Historical_Data_SQLLoader/DATA/'
page=get(base).decode('utf-8','replace'); links=re.findall(r'href="([^"]+\.zip)"',page,re.I); say('files',len(links))
T={}
for t in ('DUDETAILSUMMARY','DUDETAIL','STATION','GENUNITS','DUALLOC','PARTICIPANT','STATIONOWNER','GENUNITS_UNIT'):
    m=[l for l in links if re.search(r'(%23|#|_)'+t+r'(%23|#|_)(FILE|\d)',l)]
    if not m: say(t,'none'); continue
    u=urllib.parse.urljoin(base,m[0].replace('#','%23')); b=get(u); h,r=rows(b); T[t]=r; say(t,len(b),'bytes',len(r),'rows',m[0][-70:]); say('   ',h)
    for x in r[:2]: say('   ',json.dumps(x))
s=get('https://www.nemweb.com.au/REPORTS/CURRENT/Dispatch_SCADA/').decode(); f=sorted(re.findall(r'(PUBLIC_DISPATCHSCADA_\d{12}_\d+\.zip)',s))[-1]
_,sc=rows(get('https://www.nemweb.com.au/REPORTS/CURRENT/Dispatch_SCADA/'+f)); mw={x['DUID']:float(x['SCADAVALUE'] or 0) for x in sc}; say('scada',f,len(mw))
latest={}
for x in T['DUDETAILSUMMARY']:
    if x['DUID'] not in latest or x['START_DATE']>latest[x['DUID']]['START_DATE']: latest[x['DUID']]=x
gen=collections.defaultdict(dict)
for x in T['GENUNITS']: gen[x['GENSETID']]=x
al={}
for x in T['DUALLOC']: al.setdefault(x['DUID'],{}).setdefault(x['EFFECTIVEDATE'],[]).append(x['GENSETID'])
det={}
for x in T['DUDETAIL']:
    k=(x['EFFECTIVEDATE'],x['VERSIONNO'])
    if x['DUID'] not in det or k>det[x['DUID']][0]: det[x['DUID']]=(k,x)
st={x['STATIONID']:x for x in T['STATION']}; pa={}
for x in T['PARTICIPANT']: pa[x['PARTICIPANTID']]=x
say('not in summary',[d for d in mw if d not in latest][:40])
say('dispatch types',collections.Counter(latest[d]['DISPATCHTYPE'] for d in mw if d in latest)); say('schedule types',collections.Counter(latest[d].get('SCHEDULE_TYPE') for d in mw if d in latest))
fu=collections.Counter(); big=[]
for d in sorted(mw):
    if d not in latest: continue
    x=latest[d]; g=[gen.get(i,{}) for i in al.get(d,{}).get(max(al.get(d,{}) or ['']),[])]; e=sorted({q.get('CO2E_ENERGY_SOURCE','') for q in g}); fu[tuple(e)]+=1
    q=det.get(d,(0,{}))[1]
    say('U|'+'|'.join(str(v) for v in (d,x['REGIONID'],x['STATIONID'],st.get(x['STATIONID'],{}).get('STATIONNAME'),pa.get(x['PARTICIPANTID'],{}).get('NAME'),x['DISPATCHTYPE'],x.get('SCHEDULE_TYPE'),'/'.join(e),q.get('REGISTEREDCAPACITY'),q.get('MAXCAPACITY'),len(g),mw[d],x['END_DATE'][:10])))
say('fuels',fu)
