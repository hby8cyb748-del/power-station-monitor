import csv, gzip, io, re, sys, time, urllib.request, zipfile
BASE='https://www.nemweb.com.au/REPORTS/CURRENT/'
UA={'User-Agent':'power-station-monitor (github.com/hby8cyb748-del/power-station-monitor)','Accept-Encoding':'gzip'}
U='BW01 BW02 BW03 BW04 ER01 ER02 ER03 ER04 CALL_B_1 CALL_B_2 CPP_3 CPP_4 KPP_1 W/HOE#1 W/HOE#2 SWAN_E MPP_1 MPP_2 VP5 VP6 MP1 MP2'.split()
out=open(sys.argv[1],'w')
def say(*a): print(*a,file=out); print(*a)
def get(u):
    t=time.time()
    with urllib.request.urlopen(urllib.request.Request(u,headers=UA),timeout=90) as r:
        b=r.read(); e=r.headers.get('Content-Encoding'); n=len(b); b=gzip.decompress(b) if e=='gzip' else b
        say('GET',r.status,u[-70:],'enc',e,n,'->',len(b),f'{time.time()-t:.1f}s'); return b
def files(f):
    p=get(BASE+f+'/').decode('utf-8','replace'); d={s:BASE+f+'/'+n for n,s in re.findall(r'(PUBLIC_[A-Z_]+_(\d{12})_\d+\.zip)',p,re.I)}; d=dict(sorted(d.items())); say(f,len(d),list(d)[:1],list(d)[-3:]); return d
def rows(u,duid):
    z=zipfile.ZipFile(io.BytesIO(get(u))); t=time.time(); n=0; head=None; r=[]
    with z.open(z.namelist()[0]) as f:
        for line in io.TextIOWrapper(f,'utf-8','replace'):
            n+=1
            if line[0]=='C' and n<3: say(line.strip())
            if line[0]=='I': head=line.strip().split(','); say(line.strip()); i=head.index('DUID')
            elif line[0]=='D':
                p=line.rstrip('\r\n').split(',')
                if p[i] in U: r.append(dict(zip(head,(x.strip('"') for x in p))))
    say('lines',n,'ours',len(r),f'{time.time()-t:.1f}s'); return r
s=files('Dispatch_SCADA'); say([ (x['DUID'],x['SETTLEMENTDATE'],x['SCADAVALUE']) for x in rows(s[list(s)[-1]],0)])
for folder,cols in (('PDPASA_DUIDAvailability',('GENERATION_MAX_AVAILABILITY','GENERATION_PASA_AVAILABILITY','GENERATION_RECALL_PERIOD')),('STPASA_DUIDAvailability',('GENERATION_MAX_AVAILABILITY','GENERATION_PASA_AVAILABILITY','GENERATION_RECALL_PERIOD')),('MTPASA_DUIDAvailability',('PASAAVAILABILITY','PASAUNITSTATE','PASARECALLTIME','CARRYOVERSTATUS'))):
    f=files(folder); r=rows(f[list(f)[-1]],0); tc='DAY' if 'DAY' in r[0] else 'INTERVAL_DATETIME'
    for u in U:
        mine=sorted((x for x in r if x['DUID']==u),key=lambda x:x[tc]); seg=[]
        for x in mine:
            v='/'.join(x.get(c,'?') for c in cols)
            if seg and seg[-1][2]==v: seg[-1][1]=x[tc]
            else: seg.append([x[tc],x[tc],v])
        say(u,len(mine),'; '.join(f'{a}..{b} {v}' for a,b,v in seg[:60]))
