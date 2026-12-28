#!/usr/bin/env python3
"""Refresh the monitor from AEMO's public market files. Needs only Python's standard library.

    python3 scripts/refresh.py OUT [HISTORY.csv]

OUT gets the files the page reads (units.json, now.json, outages.json and traces.json) and state.json, which is what
this script remembers between runs. New events are added to HISTORY.csv once a day.
"""
import collections, csv, datetime as dt, gzip, io, json, pathlib, re, sys, time, urllib.parse, urllib.request, zipfile
from concurrent.futures import ThreadPoolExecutor

ROOT = 'https://www.nemweb.com.au/REPORTS/CURRENT/'
ARCHIVE = 'https://www.nemweb.com.au/Data_Archive/Wholesale_Electricity/MMSDM/{0:%Y}/MMSDM_{0:%Y_%m}/MMSDM_Historical_Data_SQLLoader/DATA/'
AGENT = 'power-station-monitor (https://github.com/hby8cyb748-del/power-station-monitor)'
AEST = dt.timezone(dt.timedelta(hours=10))  # AEMO's clock, which has no daylight saving
HALF, HOUR, DAY = dt.timedelta(minutes=30), dt.timedelta(hours=1), dt.timedelta(days=1)

READER = 2  # raise this after changing how the register is read or named, and it is read again on the next run
FUELS = {'Black coal': 'Coal', 'Brown coal': 'Coal', 'Hydro': 'Hydro', 'Wind': 'Wind', 'Solar': 'Solar', 'Battery Storage': 'Battery',
         'Natural Gas (Pipeline)': 'Gas', 'Coal seam methane': 'Gas', 'Coal mine waste gas': 'Gas', 'Landfill biogas methane': 'Gas',
         'Diesel oil': 'Diesel', 'Kerosene - non aviation': 'Diesel', 'Bagasse': 'Biomass', 'Biomass and industrial materials': 'Biomass'}
# Where AEMO's register is misspelt, out of date or unclear.
STATION_NAMES = {'CALLIDEC': 'Callide', 'SWANBANK': 'Swanbank E', 'VP': 'Vales Point', 'SNOWY2': 'Upper Tumut', 'ERGT01': 'Eraring Gas Turbine',
                 'FINLEYSF': 'Finley Solar Farm', 'MARYRSF': 'Maryborough Solar Farm', 'WDGPH': 'Western Downs Green Power Hub'}
SAME_STATION = {'CALLIDEC': 'CALLIDE', 'PTINA220': 'PTINA110'}
UNIT_LABELS = {'CALL_B_1': 'B1', 'CALL_B_2': 'B2', 'CPP_3': 'C3', 'CPP_4': 'C4', 'POAT110': '110 kV', 'POAT220': '220 kV'}
UNIT_FUELS = {'ERGT01': 'Diesel oil', 'TULLYSM1': 'Bagasse'}
KIND = {'UNPLANFORCED': 'forced', 'UNPLANMAINT': 'unplanned maintenance', 'PLANBASIC': 'planned', 'PLANEXTEND': 'planned, extended'}

iso = lambda t: t.isoformat(timespec='minutes')
moment = dt.datetime.fromisoformat
stamp_time = lambda s: dt.datetime.strptime(s, '%Y%m%d%H%M').replace(tzinfo=AEST)
aemo_time = lambda s: dt.datetime.strptime(s, '%Y/%m/%d %H:%M:%S').replace(tzinfo=AEST)
day_start = lambda s: dt.datetime.fromisoformat(s).replace(hour=4, tzinfo=AEST)  # a trading day runs from 4 am
number = lambda s: float(s) if s not in ('', None) else None
lasted = lambda gap: (lambda n, unit: f"{n} {unit}{'' if n == 1 else 's'}")(*((round(gap / HOUR), 'hour') if gap < HOUR * 48 else (round(gap / DAY), 'day')))
neat = lambda mw: round(mw) if abs(mw) >= 10 or round(mw, 1) % 1 == 0 else round(mw, 1)
on_at = lambda cap: min(5, max(.3, cap * .02))            # MW at which a unit of this size counts as generating
cut_at = lambda cap: 50 if cap >= 250 else max(5, cap / 5)  # MW a unit must be short by before it counts as limited


# ---- AEMO's files ----

def get(url):
    for wait in (2, 8, None):
        try:
            ask = urllib.request.Request(url, headers={'User-Agent': AGENT, 'Accept-Encoding': 'gzip'})
            with urllib.request.urlopen(ask, timeout=60) as r:
                body = r.read()
                return gzip.decompress(body) if r.headers.get('Content-Encoding') == 'gzip' else body
        except Exception:
            if wait is None: raise
            time.sleep(wait)


def listing(folder):
    """An AEMO folder as {run time: address}, oldest first. Run times look like 202612272150."""
    page = get(ROOT + folder + '/').decode('utf-8', 'replace')
    found = {run: f'{ROOT}{folder}/{name}' for name, run in re.findall(r'(PUBLIC_\w+?_(\d{12})_\d+\.zip)', page)}
    if not found: raise ValueError(f'No files listed in {folder}')
    return dict(sorted(found.items()))


def table(url, wanted=None):
    """The rows of one AEMO file, keyed by the file's own column names."""
    archive, head = zipfile.ZipFile(io.BytesIO(get(url))), []
    with archive.open(archive.namelist()[0]) as f:
        for cells in csv.reader(io.TextIOWrapper(f, 'utf-8', 'replace')):
            if not cells: continue
            if cells[0] == 'I': head = cells[4:]; at = 4 + head.index('DUID') if 'DUID' in head else None
            elif cells[0] == 'D' and (wanted is None or cells[at] in wanted): yield dict(zip(head, cells[4:]))


# ---- Who's who ----

def tidy(name):
    """AEMO's station names, without the shouting and the parts that every name has."""
    name = re.sub(r'\s+', ' ', name).strip()
    if name.isupper(): name = name.title()
    name = re.sub(r'\s*\((?:BESS|[^)]*Pumps)\)', '', name, flags=re.I)
    name = re.sub(r'''["']([A-Z])["']''', r'\1', name)
    name = re.sub(r'(?:battery )?energy storage system|\bBESS(?=\d|\b)', 'Battery ', name, flags=re.I)
    name = re.sub(r'(?:hydro )?power (?:station|plant)\b|gas turbine(?: station)?$', '', name, flags=re.I)
    name = re.sub(r'windfarm', 'Wind Farm', re.sub(r',? units .*$', '', name, flags=re.I), flags=re.I)
    return re.sub(r'\s+', ' ', name.replace(' And ', ' and ')).strip()


def company(name):
    """Who AEMO has the unit registered to, without the legal ending: no Pty Ltd, and no trust it acts for."""
    name = re.sub(r'\s+', ' ', name or '').strip()
    if name.isupper(): name = name.title()
    name = re.sub(r'^the trustee for (?:the )?|\s*\(?\b(?:as (?:the )?trustee|atf)\b.*$', '', name, flags=re.I)
    name = re.sub(r',?\s*\b(?:(?:pty|proprietary)\.? ?(?:ltd|limited)?|p/l|ltd|limited|pl)\b\.?(?=\s|$)', '', name, flags=re.I)
    name = re.sub(r'\b[A-Z]{6,}\b', lambda m: m[0].capitalize(), name.replace(' And ', ' and '))
    return re.sub(r'\s+', ' ', name).strip(' (,')


def read_register(month):
    """Every generating unit and battery in AEMO's register for that month, and the IDs of everything else in it, such as pumps."""
    base = ARCHIVE.format(month); links = re.findall(r'href="([^"]+\.zip)"', get(base).decode('utf-8', 'replace'), re.I)

    def load(name):
        link = next((x for x in links if re.search(rf'(?:%23|#){name}(?:%23|#)FILE01', x, re.I)), None)
        if not link: raise ValueError(f'{name} is missing')
        return list(table(urllib.parse.urljoin(base, link.replace('#', '%23'))))
    newest = lambda rows, key, order: {r[key]: r for r in sorted(rows, key=order)}
    version = lambda r: (r['EFFECTIVEDATE'], int(r['VERSIONNO']))
    summary = newest(load('DUDETAILSUMMARY'), 'DUID', lambda r: r['START_DATE'])
    detail = newest(load('DUDETAIL'), 'DUID', version)
    stations = {r['STATIONID']: r['STATIONNAME'] for r in load('STATION')}
    owners = newest(load('PARTICIPANT'), 'PARTICIPANTID', lambda r: r['LASTCHANGED'])
    sets = {r['GENSETID']: r for r in load('GENUNITS')}
    parts = collections.defaultdict(dict)
    for r in load('DUALLOC'): parts[r['DUID']].setdefault(version(r), []).append(r['GENSETID'])

    units, others = [], []
    for duid, s in summary.items():
        site = stations.get(s['STATIONID'], s['STATIONID'])
        if s['DISPATCHTYPE'] == 'LOAD' or 'Dummy' in site or s['END_DATE'][:10] < f'{month:%Y/%m/%d}': others.append(duid); continue
        made = [sets[g] for g in parts[duid][max(parts[duid])] if g in sets] if parts[duid] else []
        source = [UNIT_FUELS[duid]] if duid in UNIT_FUELS else sorted({g['CO2E_ENERGY_SOURCE'] for g in made} - {''})
        d = detail.get(duid, {})
        # A farm or battery is registered at the size of its equipment, but can only send out its maximum capacity.
        sizes = [number(d.get(k)) or 0 for k in ('REGISTEREDCAPACITY', 'MAXCAPACITY')]
        firm = s['DISPATCHTYPE'] == 'GENERATOR' and s['SCHEDULE_TYPE'] == 'SCHEDULED'; cap = sizes[0] if firm and sizes[0] else sizes[1] or sizes[0]
        store = number(d.get('MAXSTORAGECAPACITY')) or sum(number(g.get('MAXSTORAGECAPACITY')) or 0 for g in made)
        fuel = 'Battery' if s['DISPATCHTYPE'] == 'BIDIRECTIONAL' else FUELS.get(source[0], 'Other') if source else 'Other'
        units.append({'id': duid, 'site': SAME_STATION.get(s['STATIONID'], s['STATIONID']), 'station': STATION_NAMES.get(s['STATIONID']) or tidy(site),
                      'state': s['REGIONID'].rstrip('1'), 'fuel': fuel, 'source': ' and '.join(x.replace(' (Pipeline)', '').replace(' - non aviation', '').replace(' Storage', '') for x in source) or fuel,
                      'owner': company(owners.get(s['PARTICIPANTID'], {}).get('NAME') or s['PARTICIPANTID']), 'cap': neat(cap),
                      'mwh': round(store) if fuel == 'Battery' and store else None, 'class': s['SCHEDULE_TYPE'].capitalize()})
    return {'units': sorted(units, key=lambda u: (u['station'], u['site'], u['id'])), 'others': sorted(others)}


def label(units):
    """Short names for the units of one station, such as 3, or Battery and Solar where it has both."""
    groups = collections.defaultdict(list)
    for u in units: groups[u['site']].append(u)
    for mine in groups.values():
        digits = {u['id']: (re.search(r'(\d+)$', u['id']) or [0, '1'])[1].lstrip('0') for u in mine}
        for u in mine:
            n, alike = digits[u['id']], [x for x in mine if x['fuel'] == u['fuel']]
            if len(mine) == 1: u['no'] = ''
            elif len(alike) < len(mine): u['no'] = u['fuel'] if len(alike) == 1 else f"{u['fuel']} {n}"
            elif n and len(set(digits.values())) == len(mine): u['no'] = n
            else: u['no'] = u['id'][next(i for i in range(99) if len({x['id'][i:i + 1] for x in mine}) > 1):]
            u['no'] = UNIT_LABELS.get(u['id'], u['no'])


Unit = collections.namedtuple('Unit', 'id name fuel cap')


# ---- Live output ----

def read_output(state, traces, book, now):
    """Take in every new reading: the latest output, each unit's last 24 hours, and who started or stopped."""
    files, since = listing('Dispatch_SCADA'), f'{now - DAY:%Y%m%d%H%M}'
    recent, last = set(list(files)[-36:]), state['read_to']
    want = [s for s in files if s >= since and (s in recent and s > last or s[-2:] in ('00', '20', '40') and s not in traces['at'])]

    def one(run):
        try: return {r['DUID']: number(r['SCADAVALUE']) for r in table(files[run])}
        except Exception as e: print(f'Skipped {run}: {e}')
    with ThreadPoolExecutor(8) as pool: got = [(run, row) for run, row in zip(want, pool.map(one, want)) if row]
    for run, row in got:
        for duid in row.keys() - state['units'].keys(): state['units'][duid] = {'new': True}
        for duid, me in state['units'].items():
            mw = row.get(duid)
            if mw is None: continue
            if run >= me.get('at', ''): me.update(mw=round(mw, 1), at=run)
            if run <= last and not me.get('new') or duid not in book: continue
            u = book[duid]; on = mw >= on_at(u.cap)
            me.setdefault('on', on)
            if on == me['on']: me.pop('turn', None)
            elif 'turn' not in me: me['turn'] = run  # one odd reading is not a change, two in a row are
            else:
                was, turned = me.get('since'), stamp_time(me.pop('turn')); me.update(on=on, since=iso(turned))
                if not me.get('new') and (u.fuel == 'Coal' or u.fuel == 'Gas' and u.cap >= 200):
                    record(state, me['since'], u, 'went offline' if not on else f'back online after {lasted(turned - moment(was))}' if was else 'back online')
        if run[-2:] in ('00', '20', '40'): keep(traces, run, row)
    for me in state['units'].values(): me.pop('new', None)
    while traces['at'] and traces['at'][0] < since:
        traces['at'].pop(0)
        for line in traces['mw'].values(): line.pop(0)
    if got: state['read_to'] = max(last, got[-1][0])
    if not state['read_to']: raise ValueError('No output could be read')


def keep(traces, run, row):
    """Put one reading of every unit in its place in the last 24 hours."""
    i = next((i for i, s in enumerate(traces['at']) if s > run), len(traces['at']))
    for duid in row.keys() - traces['mw'].keys(): traces['mw'][duid] = [None] * len(traces['at'])
    traces['at'].insert(i, run)
    for duid, line in traces['mw'].items(): v = row.get(duid); line.insert(i, None if v is None else neat(v))


def latest(log):
    """The last few changes of each unit. All of them are in history.csv."""
    seen = collections.Counter(); keep = []
    for e in log:
        seen[e['unit']] += 1
        if seen[e['unit']] <= 8: keep.append(e)
    return keep[:800]


def record(state, at, u, text):
    entry = {'at': at, 'unit': u.id, 'name': u.name, 'text': text}
    state['log'].insert(0, entry); state['pending'].append(entry); state['new'].append(entry)


# ---- What AEMO lists as available ----

def half_hours(url, book):
    """{unit: [[start, end, offered?, MW available, recall hours], ...]}, near-equal neighbours joined. Not wind or solar farms, which don't report it."""
    out = collections.defaultdict(list)
    for r in sorted(table(url, book), key=lambda r: r['INTERVAL_DATETIME']):
        free = number(r['GENERATION_PASA_AVAILABILITY'])
        if free is None: continue
        end, mine, cap = aemo_time(r['INTERVAL_DATETIME']), out[r['DUID']], book[r['DUID']].cap
        offered, least = (number(r['GENERATION_MAX_AVAILABILITY']) or 0) >= on_at(cap), on_at(cap)
        p = mine[-1] if mine else None
        if p and p[1] == iso(end - HALF) and p[2] == offered and abs(p[3] - free) <= cap * .03 and (p[3] < least) == (free < least): p[1] = iso(end); p[3] = min(p[3], free)
        else: mine.append([iso(end - HALF), iso(end), offered, free, number(r['GENERATION_RECALL_PERIOD'])])
    return out


def days(url, book, before='9999'):
    """{unit: [[first day, day after the last, MW available, AEMO's state, recall days], ...]}"""
    out = collections.defaultdict(list)
    for r in sorted(table(url, book), key=lambda r: r['DAY']):
        d = aemo_time(r['DAY']).date(); mine = out[r['DUID']]
        if str(d) >= before: continue
        cell = [number(r['PASAAVAILABILITY']), r.get('PASAUNITSTATE', ''), number(r.get('PASARECALLTIME'))]
        if mine and mine[-1][2:] == cell and mine[-1][1] == str(d): mine[-1][1] = str(d + DAY)
        else: mine.append([str(d), str(d + DAY), *cell])
    return out


def read_outlook(state, book, now, problems):
    """Keep the newest pre-dispatch, short term and medium term files, fetching only what has changed."""
    def refresh(key, files, run, read):
        if (state.get(key) or {}).get('run') != run: state[key] = {'run': run, 'units': read(files[run])}
    begins = lambda saved: min((rows[0][0] for rows in saved['units'].values()), default='')
    ends = lambda saved: max((rows[-1][1] for rows in saved['units'].values()), default='')
    for key, folder, gap in (('pd', 'PDPASA_DUIDAvailability', 25), ('st', 'STPASA_DUIDAvailability', 55)):
        try:
            if now - stamp_time((state.get(key) or {}).get('run', '200001010000')) > dt.timedelta(minutes=gap):
                files, kept, read = listing(folder), state.get(key), lambda url: half_hours(url, book); runs = list(files); refresh(key, files, runs[-1], read)
                # Early each afternoon the short term file moves on a day, sometimes before the pre-dispatch file does.
                # Until that one catches up, the run before is used, so that no day goes missing between them.
                pd = state.get('pd')
                if key == 'st' and pd and now - stamp_time(pd['run']) < HOUR * 2 and begins(state['st']) > ends(pd):
                    if kept and begins(kept) <= ends(pd): state['st'] = kept
                    elif len(runs) > 1: refresh('st', files, runs[-2], read)
        except Exception as e: problems.append(f'{folder}: {e}')
    try:
        if now - moment(state.get('mt_checked', '2000-01-01T00:00+10:00')) > dt.timedelta(minutes=50):
            files = listing('MTPASA_DUIDAvailability')
            refresh('mt', files, list(files)[-1], lambda url: days(url, book))
            # A run covers the days from the next Sunday on, so this week's days are in the last run before this week.
            sunday = now - DAY * ((now.weekday() + 1) % 7)
            refresh('week', files, [r for r in files if r < f'{sunday:%Y%m%d}0000'][-1], lambda url: days(url, book, str((sunday + DAY * 7).date())))
            state['mt_checked'] = iso(now)
    except Exception as e: problems.append(f'MTPASA_DUIDAvailability: {e}')


Part = collections.namedtuple('Part', 'start end available offered recall exact')


def day_list(duid, state):
    new = ((state.get('mt') or {}).get('units') or {}).get(duid, [])
    old = ((state.get('week') or {}).get('units') or {}).get(duid, [])
    first = new[0][0] if new else '9999'
    return [[a, min(b, first), *rest] for a, b, *rest in old if a < first] + new


def timeline(duid, state, now, daily):
    """What is listed as available from now on: half hours for the coming week, then days."""
    parts = []
    for key, stale in (('pd', 6), ('st', 12)):
        saved = state.get(key)
        if not saved or now - stamp_time(saved['run']) > HOUR * stale: continue
        for a, b, offered, free, recall in saved['units'].get(duid, []):
            a = max(moment(a), parts[-1].end if parts else now); b = moment(b)
            if b > a: parts.append(Part(a, b, free, offered, recall, True))
    first, last = (parts[0].start, parts[-1].end) if parts else (None, None)
    for a, b, free, _, _ in daily:
        a, b = max(day_start(a), now), day_start(b)
        for x, y in ((a, b),) if first is None else ((a, min(b, first)), (max(a, last), b)):
            if y > x and free is not None: parts.append(Part(x, y, free, None, None, False))
    return sorted(parts, key=lambda p: p.start)


def day_row(daily, t):
    """The daily file's entry for the trading day that a moment falls in."""
    d = str((t - HOUR * 4).date())
    return next((r for r in daily if r[0] <= d < r[1]), None)


def label_at(daily, t): return (day_row(daily, t) or [''] * 5)[3]


def usual(daily, t, cap):
    """The unit's normal availability at that time of year: the nearest day AEMO lists with no derating."""
    d = (t - HOUR * 4).date(); best = None
    for a, b, mw, state, _ in daily:
        if state != 'NODERATINGS' or not mw: continue
        a, b = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
        away = (a - d).days if d < a else (d - b).days + 1 if d >= b else 0
        if best is None or away < best[0]: best = (away, mw)
    return best[1] if best else cap


def level(part, u, daily):
    state = label_at(daily, part.start)
    if state == 'RETIRED' and not part.exact: return 'retired'
    if part.available < on_at(u.cap): return {'INACTIVERESERVE': 'reserve', 'MOTHBALLED': 'mothballed'}.get(state, 'out')
    if u.fuel == 'Coal' and part.offered is False: return 'reserve'
    # Hydro stations and batteries offer less when water or charge is short, which is not a fault.
    if u.fuel in ('Hydro', 'Battery') and not state.startswith('DERATING'): return 'ok'
    return 'limited' if usual(daily, part.start, u.cap) - part.available >= cut_at(u.cap) else 'ok'


def windows(u, parts, daily, now):
    """Join the timeline into spells of out, limited, in reserve, mothballed and retired."""
    out, edge = [], max((p.end for p in parts if p.exact), default=now)
    last = day_row(daily, edge - HALF)  # what the daily file has for the last day that the half hours cover
    for p in parts:
        lv, state = level(p, u, daily), label_at(daily, p.start)
        # The two files' figures differ a little, so a limit that both of them list carries on into the daily one.
        if lv == 'ok' and p.start == edge and out and out[-1]['level'] == 'limited' and state.startswith('DERATING') and day_row(daily, p.start) is last and abs(p.available - out[-1]['tail']) <= u.cap * .1: lv = 'limited'
        kind, sharp = next((v for k, v in KIND.items() if state.endswith(k)), None), p.exact and p.end < edge
        w = out[-1] if out else None
        if w and w['level'] == lv and p.start - w['end'] <= HOUR: w.update(end=p.end, exact_end=sharp, low=min(w['low'], p.available), tail=p.available, kind=w['kind'] or kind)
        else: out.append({'unit': u.id, 'level': lv, 'start': p.start, 'end': p.end, 'exact_start': p.exact, 'exact_end': sharp, 'low': p.available, 'tail': p.available, 'kind': kind, 'full': None})
    for a, b in zip(out, out[1:]):
        # A few hours of rising output after a unit returns is part of the return, not a new restriction.
        if a['level'] in ('out', 'reserve') and b['level'] == 'limited' and b['end'] - b['start'] < DAY * 3: a['full'] = b['end']; b['level'] = 'ok'
    end, found = parts[-1].end if parts else None, []
    for w in out:
        long = w['end'] - w['start']
        if w['level'] == 'ok' or w['level'] == 'limited' and long < HOUR * 2: continue
        if w['level'] == 'reserve' and long < DAY and w['start'] > now: continue
        w['open'] = w['end'] == end
        # A spell still going where the half hours stop ends there only if the daily file knows about it. Otherwise that is the soonest it could end.
        w['least'] = not w['open'] and w['end'] == edge and not (last and last[2] is not None and level(Part(edge - HALF, edge, last[2], None, None, False), u, daily) == w['level'])
        found.append(w)
    return found


def written(t, exact): return iso(t) if exact else str((t - HOUR * 4).date())


# ---- Put it together ----

def follow(state, found, book, now):
    """Carry each spell's history from run to run, and note new outages and moved return dates. A spell marked near
    'about' or 'before' was under way when this began, so its first day is only known roughly."""
    old = collections.defaultdict(list)
    for s in state['spells']: old[s['unit']].append(s)
    state['spells'] = []
    say = lambda s: 'further notice' if not s else f'{moment(s).day} {moment(s):%b}' + ('' if moment(s).year == now.year else f' {moment(s).year}')
    day = lambda s: s[:10] if s else s
    loud = lambda duid: book[duid].fuel != 'Battery' and book[duid].cap >= 50
    for w in found:
        start, back = written(w['start'], w['exact_start']), None if w['open'] else written(w['end'], w['exact_end'])
        far, u, told = back or '9999-12-31', book[w['unit']], '' if w['least'] else back  # '' means no return date yet, only the soonest it could be
        s = next((s for s in old[u.id] if 'used' not in s and s['level'] == w['level'] and s['from'][:10] <= far[:10] and start[:10] <= (s['back'] or '9999-12-31')[:10]), None)
        near, big = w['start'] < now + DAY * 60, w['level'] == 'out' or w['end'] - w['start'] >= DAY
        tell = near and big and loud(u.id) and w['level'] in ('out', 'limited', 'reserve')
        if s is None:
            new = {'unit': u.id, 'level': w['level'], 'from': start, 'first_seen': iso(now)[:10], 'first_back': None, 'told': told}
            if tell and w['level'] != 'reserve' and u.id in state['known']:
                what = 'outage listed' if w['level'] == 'out' else f"limit of {w['low']:.0f} MW listed"
                record(state, iso(now), u, f'{what}, {say(start)} ' + ('with no end date' if not back else f'to {say(back)}' + (' or later' if w['least'] else '')))
        else:
            s['used'] = True; new = {k: v for k, v in s.items() if k != 'used'}
            if w['start'] > now: new['from'] = start  # a spell under way keeps the start it was first seen with
            if day(s['told']) != day(told):
                if told == '': text = s['told'] and day(back) > day(s['told']) and f"return date moved from {say(s['told'])} to {say(back)} or later"
                elif s['told'] == '': text = back and f'return date set for {say(back)}'
                else: text = f"return date moved from {say(s['told'])} to {say(back)}"
                if text and tell: record(state, iso(now), u, text)
                if tell or not text or not near: new['told'] = told
        if told and not new['first_back'] and new.get('near') != 'before': new['first_back'] = told
        new['least'] = w['least'] or None
        new.update(back=back, full=w['full'] and iso(w['full']), low=round(w['low']), kind=w['kind'])
        state['spells'].append(new)
    for mine in old.values():
        for s in mine:
            if 'used' not in s and s['level'] == 'out' and s['unit'] in book and loud(s['unit']) and iso(now)[:10] < s['from'][:10] < iso(now + DAY * 60)[:10]:
                record(state, iso(now), book[s['unit']], f"outage of {say(s['from'])} to {say(s['back'])} is no longer listed")


def status(u, me, parts, spells, daily, now):
    """One word for the unit now, and when that is due to change."""
    here = parts[0] if parts and parts[0].start <= now + HALF else None
    current = lambda lv: next((s for s in spells if s['level'] == lv and moment(s['from']).replace(tzinfo=AEST) <= now + HALF), None)
    took = lambda s, *keys: {k: s.get(k) for k in keys}
    if me.get('mw') is not None and u.fuel == 'Battery' and me['mw'] <= -on_at(u.cap): return {'status': 'charging'}
    if me.get('on'):
        s = current('limited')
        if not s: return {'status': 'running'}
        return {'status': 'limited', **took(s, 'back', 'least', 'low', 'kind', 'first_back', 'from', 'near'), **({'low': round(here.available)} if here else {})}
    if not here: return {'status': 'idle'}
    now_is = level(here, u, daily)
    if now_is == 'out': return {'status': 'out', **took(current('out') or {}, 'back', 'least', 'full', 'kind', 'first_back', 'from', 'near')}
    if now_is == 'mothballed': return {'status': 'mothballed', **took(current('mothballed') or {}, 'back')}
    offers = lambda p: p.offered if p.exact else p.available >= on_at(u.cap)
    offered = next((p for p in parts if offers(p)), None); waiting = offered and offered.start > now + HALF
    out = {'status': 'idle' if u.fuel == 'Battery' else 'standby' if u.fuel != 'Coal' and now_is != 'reserve' else 'reserve' if waiting or not offered else 'off',
           'recall': here.recall if here.recall and here.recall < 2400 else None}
    if waiting and u.fuel != 'Battery':
        out['back'] = written(offered.start, offered.exact)
        # The daily file has no offers in it, so a unit not offered all week is only known to be off until the half hours stop.
        last = None if offered.exact else day_row(daily, offered.start - HALF)
        if last and last[2] is not None and last[2] >= on_at(u.cap) and offered.start == max((p.end for p in parts if p.exact), default=None): out['least'] = True; return out
        full = u.fuel == 'Coal' and next((p for p in parts if p.start > offered.start and usual(daily, p.start, u.cap) - p.available < cut_at(u.cap)), None)
        if full and full.start - offered.start < DAY * 3: out['full'] = written(full.start, full.exact)
    return out


def main(out, history=None):
    out, now, problems = pathlib.Path(out), dt.datetime.now(AEST), []
    load = lambda p: json.loads(p.read_text()) if p.exists() else None
    save = lambda name, what: (out / name).write_text(json.dumps(what, ensure_ascii=False, separators=(',', ':')))
    state = load(out / 'state.json') or {}
    for key, empty in (('units', {}), ('log', []), ('spells', []), ('pending', []), ('known', []), ('read_to', '')): state.setdefault(key, empty)
    state['new'], state['known'] = [], set(state['known'])
    traces, register = load(out / 'traces.json') or {'at': [], 'mw': {}}, load(out / 'units.json') or {}

    # AEMO's register comes out monthly, about a week into the next month.
    month = (now.replace(day=1) - DAY).replace(day=1)
    have = register.get('month') if register.get('reader') == READER else None
    if have != f'{month:%Y-%m}' and not (have and register.get('tried') == str(now.date())):
        for m in (month, (month - DAY).replace(day=1)):
            if have == f'{m:%Y-%m}': register['tried'] = str(now.date()); break
            try: register = {'month': f'{m:%Y-%m}', 'tried': str(now.date()), 'reader': READER, **read_register(m)}; break
            except Exception as e: print(f'No register for {m:%Y-%m}: {e}')
    if not register.get('units'): sys.exit('AEMO’s register could not be read, and none is saved from before.')
    units = {u['id']: u for u in register['units'] if u.get('class') != 'New'}
    # Units are numbered among the ones AEMO still meters, because the register keeps some that have gone.
    gone = lambda i: state['units'] and (i not in state['units'] or state['units'][i].get('at', '9') < f'{now - DAY * 7:%Y%m%d%H%M}')
    label([u for u in units.values() if not gone(u['id'])]); label([u for u in units.values() if gone(u['id'])])
    book = {i: Unit(i, f"{u['station']} {u['no']}".strip(), u['fuel'], u['cap']) for i, u in units.items()}

    try: read_output(state, traces, book, now)
    except Exception as e: problems.append(f'Dispatch_SCADA: {e}')
    read_outlook(state, book, now, problems)
    for p in problems: print('::warning::' + p)
    if not state['read_to'] or not state.get('mt'): sys.exit('AEMO could not be read, and nothing is saved from before.')

    fresh = f'{stamp_time(state["read_to"]) - HALF:%Y%m%d%H%M}'
    live = {i: me for i, me in state['units'].items() if me.get('at', '') >= f'{now - DAY * 7:%Y%m%d%H%M}'}
    plan, found = {}, []
    for i in live.keys() & book.keys():
        daily = day_list(i, state)
        top = max([d[2] for d in daily if d[2]], default=0)
        if top > units[i]['cap']: units[i]['cap'] = round(top); book[i] = book[i]._replace(cap=top)
        parts = timeline(i, state, now, daily); plan[i] = (daily, parts); found += windows(book[i], parts, daily, now)
    follow(state, found, book, now)
    mine = collections.defaultdict(list)
    for s in state['spells']: mine[s['unit']].append(s)

    rows = {}
    for i in plan:
        me = state['units'][i]; mw = me['mw'] if me['at'] >= fresh else None
        row = {'mw': None if mw is None else neat(mw), 'since': me.get('since'),
               **status(book[i], {**me, 'mw': mw}, plan[i][1], mine[i], plan[i][0], now)}
        rows[i] = {k: v for k, v in row.items() if v is not None and v is not False}
    # Units that started after the last register came out: shown by their AEMO ID until the next one.
    extra = [{'id': i, 'site': i, 'station': i, 'no': '', 'state': '', 'fuel': 'Other', 'source': 'Not in AEMO’s register yet', 'owner': '', 'cap': round(max(abs(v or 0) for v in traces['mw'].get(i, [0]))) or 1, 'mwh': None, 'class': 'New'}
             for i in live.keys() - book.keys() - set(register['others'])]
    for u in extra: me = state['units'][u['id']]; rows[u['id']] = {'mw': neat(me['mw']), 'status': 'running' if me['mw'] >= on_at(u['cap']) else 'idle'}

    state['known'] = sorted(state['known'] | set(plan)); state['log'] = latest(state['log'])
    out.mkdir(parents=True, exist_ok=True)
    save('units.json', {**register, 'units': list(units.values()) + sorted(extra, key=lambda u: u['id'])})
    save('now.json', {'checked': iso(now), 'output_at': iso(stamp_time(state['read_to'])), 'outlook_at': iso(stamp_time((state.get('pd') or state['mt'])['run'])),
                      'days_at': iso(stamp_time(state['mt']['run'])), 'units': dict(sorted(rows.items())), 'log': [{k: e[k] for k in ('at', 'unit', 'text')} for e in state['log']]})
    save('outages.json', {'checked': iso(now), 'spells': sorted(({k: v for k, v in s.items() if v is not None and k not in ('told', 'first_seen')} for s in state['spells']), key=lambda s: (s['from'], s['unit']))})
    save('traces.json', {**traces, 'checked': iso(now)})
    if history and state['pending'] and state.get('history_day') != str(now.date()):
        path = pathlib.Path(history); first = not path.exists()
        with path.open('a', newline='') as f:
            w = csv.writer(f)
            if first: w.writerow(['time_aest', 'unit', 'name', 'event'])
            w.writerows([e['at'], e['unit'], e['name'], e['text']] for e in state['pending'])
        state['pending'] = []; state['history_day'] = str(now.date())
    changes = [f"{e['name']} {e['text']}" for e in state.pop('new')]
    save('state.json', state)
    print(f"{len(rows)} units, {len(state['spells'])} spells. Output at {state['read_to']}, outlook at {(state.get('pd') or {}).get('run')}, days at {state['mt']['run']}. "
          f"Changes: {'; '.join(changes[:40]) or 'none'}")
    if now - stamp_time(state['read_to']) > HOUR * 6: sys.exit('AEMO output has not updated for more than six hours.')


if __name__ == '__main__':
    main(*sys.argv[1:])
