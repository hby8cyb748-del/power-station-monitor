"""One-off: when did every unit last start or stop, when did the outages now under way begin, and when were they first due to end?"""
import collections, concurrent.futures as cf, datetime as dt, io, json, re, sys, time, zipfile, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import refresh as R
RAW = 'https://raw.githubusercontent.com/hby8cyb748-del/power-station-monitor/data-next/'
out = open(sys.argv[1], 'w'); say = lambda *a: (print(*a, file=out, flush=True), print(*a, flush=True))
result, t0 = {}, time.time()
save = lambda: open(sys.argv[1].replace('.txt', '.json'), 'w').write(json.dumps(result, separators=(',', ':')))
state, units, spells = (json.loads(R.get(RAW + f)) for f in ('state.json', 'units.json', 'outages.json'))
units = {u['id']: u for u in units['units']}

# 1. Starts and stops, reading backwards one day at a time.
ARC = 'https://www.nemweb.com.au/REPORTS/ARCHIVE/Dispatch_SCADA/'
page = R.get(ARC).decode('utf-8', 'replace')
files = dict(sorted({d: n for n, d in re.findall(r'(PUBLIC_DISPATCHSCADA_(\d{8})\.zip)', page)}.items(), reverse=True))
say(len(files), 'archive days', list(files)[-1], 'to', list(files)[0], page.count('.zip'))
row = re.compile(rb'^D,DISPATCH,UNIT_SCADA,\d+,"([^"]+)",([^,]+),([-\d.]+)', re.M)

def parse(blob):
    z = zipfile.ZipFile(io.BytesIO(blob)); got = []
    for m in row.finditer(z.read(z.namelist()[0])): got.append((m[2].decode(), float(m[3]))); stamp = m[1].decode()
    return (re.sub(r'\D', '', stamp)[:12], dict(got)) if got else None

def one_day(name):
    z = zipfile.ZipFile(io.BytesIO(R.get(ARC + name)))
    return [p for p in map(lambda n: parse(z.read(n)), z.namelist()) if p]

live = {i for i in state['units'] if i in units}
now_on, since, first_of, odd, events = {}, {}, {}, {}, []
firm = {i for i in live if units[i]['fuel'] in ('Coal',) or units[i]['fuel'] == 'Gas' and units[i]['cap'] >= 200}
def back(run, r):
    """Take the readings of one interval, going back in time."""
    for i in list(live):
        mw = r.get(i)
        if mw is None: continue
        on = mw >= R.on_at(units[i]['cap'])
        if i not in now_on: now_on[i] = on; first_of[i] = run; continue
        if on == now_on[i]: first_of[i] = run; odd.pop(i, None); continue
        if i not in odd: odd[i] = run; continue
        # two readings in a row the other way: the present state began at first_of
        events.append((i, first_of[i], now_on[i])) if i in firm else None
        if i not in since: since[i] = (first_of[i], now_on[i])
        now_on[i] = on; first_of[i] = odd.pop(i)
current = R.listing('Dispatch_SCADA'); newest_archive = list(files)[0]
later = [r for r in current if r[:8] > newest_archive or r == f'{dt.datetime.strptime(newest_archive, "%Y%m%d") + dt.timedelta(1):%Y%m%d}0000']
say(len(later), 'recent files', later[0], later[-1])
with cf.ThreadPoolExecutor(4) as pool: recent = [p for p in pool.map(lambda r: parse(R.get(current[r])), later) if p]
for run, r in sorted(recent, key=lambda p: p[0], reverse=True): back(run, r)
say('recent done', round(time.time() - t0), 's; found', len(since))
days = list(files)
def fetch(d):
    for wait in (20, 60, None):
        try: return one_day(files[d])
        except Exception as e:
            say(d, 'failed:', e)
            if wait is None or '403' not in str(e): return []
            time.sleep(wait)
missed = 0
for k, d in enumerate(days):
    got = fetch(d); missed = 0 if got else missed + 1
    if missed >= 3: say('gave up at', d); break
    for run, r in sorted(got, key=lambda p: p[0], reverse=True): back(run, r)
    if k % 15 == 0: say(d, round(time.time() - t0), 's; found', len(since), 'of', len(live))
    done = {i for i in live if i in since}
    if k >= 92 and not any(i in firm for i in live - done): break
    if k >= 92: live -= done
    if time.time() - t0 > 1080: say('stopped early at', d); break
    time.sleep(.8)
k = min(k, len(days) - 1)
result['since'] = {i: [a, on] for i, (a, on) in since.items()}; result['oldest'] = days[k]
result['never'] = sorted(i for i in units if i in state['units'] and i not in since)
result['events'] = sorted(events, key=lambda e: e[1], reverse=True)
save(); say('events', len(events), 'no change found for', len(result['never']), result['never'][:60])

# 2. Outages under way: when they were first listed, from the weekly files as far back as AEMO keeps them.
mt = R.listing('MTPASA_DUIDAvailability'); say(len(mt), 'MTPASA files', list(mt)[0], list(mt)[-1])
now = dt.datetime.now(R.AEST); sunday = (now - R.DAY * ((now.weekday() + 1) % 7)).replace(hour=0, minute=0)
seen = [s for s in spells['spells'] if s['level'] in ('out', 'limited', 'mothballed')]
some = {s['unit']: R.Unit(s['unit'], '', units[s['unit']]['fuel'], units[s['unit']]['cap']) for s in seen}
weeks = []
for week in range(120):
    start = sunday - R.DAY * 7 * week; runs = [r for r in mt if r < f'{start:%Y%m%d}0000']
    if not runs or R.stamp_time(runs[-1]) < start - R.DAY * 9: break
    weeks.append((start, runs[-1]))
say(len(weeks), 'weeks', weeks[-1])
def read(w):
    keep = {}
    for i, rows in R.days(mt[w[1]], some).items(): keep[i] = [r[:4] for r in rows]
    return keep
with cf.ThreadPoolExecutor(1) as pool: result['weeks'] = [[str(w[0].date()), w[1], got] for w, got in zip(weeks, pool.map(read, weeks))]
result['spells'] = seen; save(); say('done', round(time.time() - t0), 's', len(json.dumps(result['weeks'])))
