#!/usr/bin/env python3
"""Refresh the monitor from AEMO's public market files. Needs only Python's standard library.

    python3 scripts/refresh.py OUT [HISTORY.csv]

OUT holds latest.json (what the page reads) and state.json (what this script remembers between runs).
New events are also added to HISTORY.csv.
"""
import collections, csv, datetime as dt, gzip, io, json, pathlib, re, sys, time, urllib.request, zipfile
from concurrent.futures import ThreadPoolExecutor

ROOT = 'https://www.nemweb.com.au/REPORTS/CURRENT/'
AGENT = 'power-station-monitor (https://github.com/hby8cyb748-del/power-station-monitor)'
AEST = dt.timezone(dt.timedelta(hours=10))  # AEMO's clock, which has no daylight saving
HALF, HOUR, DAY = dt.timedelta(minutes=30), dt.timedelta(hours=1), dt.timedelta(days=1)
ON = 5    # MW. At or above this, a unit is generating.
CUT = 50  # MW. A unit that is short by less than this counts as unrestricted.

Unit = collections.namedtuple('Unit', 'id station no state fuel cap')
UNITS = [Unit(*(int(x) if i == 5 else x for i, x in enumerate(row.split('|')))) for row in '''
BW01|Bayswater|1|NSW|Coal|660
BW02|Bayswater|2|NSW|Coal|685
BW03|Bayswater|3|NSW|Coal|685
BW04|Bayswater|4|NSW|Coal|685
ER01|Eraring|1|NSW|Coal|720
ER02|Eraring|2|NSW|Coal|720
ER03|Eraring|3|NSW|Coal|720
ER04|Eraring|4|NSW|Coal|720
VP5|Vales Point|5|NSW|Coal|660
VP6|Vales Point|6|NSW|Coal|660
MP1|Mt Piper|1|NSW|Coal|730
MP2|Mt Piper|2|NSW|Coal|730
CALL_B_1|Callide|B1|QLD|Coal|350
CALL_B_2|Callide|B2|QLD|Coal|350
CPP_3|Callide|C3|QLD|Coal|466
CPP_4|Callide|C4|QLD|Coal|466
KPP_1|Kogan Creek||QLD|Coal|744
MPP_1|Millmerran|1|QLD|Coal|435
MPP_2|Millmerran|2|QLD|Coal|435
SWAN_E|Swanbank E||QLD|Gas|385
W/HOE#1|Wivenhoe|1|QLD|Pumped hydro|285
W/HOE#2|Wivenhoe|2|QLD|Pumped hydro|285'''.split('\n')[1:]]
IDS = {u.id for u in UNITS}
NAME = {u.id: f'{u.station} {u.no}'.strip() for u in UNITS}
KIND = {'PLANBASIC': 'planned', 'PLANEXTEND': 'planned, extended', 'UNPLANFORCED': 'forced', 'UNPLANMAINT': 'unplanned maintenance'}

iso = lambda t: t.isoformat(timespec='minutes')
moment = dt.datetime.fromisoformat
stamp_time = lambda s: dt.datetime.strptime(s, '%Y%m%d%H%M').replace(tzinfo=AEST)
aemo_time = lambda s: dt.datetime.strptime(s, '%Y/%m/%d %H:%M:%S').replace(tzinfo=AEST)
day_start = lambda s: dt.datetime.fromisoformat(s).replace(hour=4, tzinfo=AEST)  # a trading day runs from 4 am
number = lambda s: float(s) if s not in ('', None) else None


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


def table(url):
    """The rows for our units in one AEMO file, keyed by the file's own column names."""
    archive, head, at, rows = zipfile.ZipFile(io.BytesIO(get(url))), [], None, []
    with archive.open(archive.namelist()[0]) as f:
        for line in io.TextIOWrapper(f, 'utf-8', 'replace'):
            if line.startswith('I,'):
                head = line.strip().split(','); at = head.index('DUID')
            elif line.startswith('D,'):
                cells = line.rstrip('\r\n').split(',')
                if cells[at] in IDS: rows.append(dict(zip(head, (c.strip('"') for c in cells))))
    return rows


def half_hours(url):
    """{unit: [[start, end, MW offered, MW available, recall hours], ...]}, equal neighbours joined."""
    out = collections.defaultdict(list)
    for r in sorted(table(url), key=lambda r: r['INTERVAL_DATETIME']):
        end = aemo_time(r['INTERVAL_DATETIME']); mine = out[r['DUID']]
        cell = [number(r[f'GENERATION_{k}']) for k in ('MAX_AVAILABILITY', 'PASA_AVAILABILITY', 'RECALL_PERIOD')]
        if mine and mine[-1][2:] == cell and mine[-1][1] == iso(end - HALF): mine[-1][1] = iso(end)
        else: mine.append([iso(end - HALF), iso(end), *cell])
    return out


def days(url):
    """{unit: [[first day, day after the last, MW available, AEMO's state, recall days], ...]}"""
    out = collections.defaultdict(list)
    for r in sorted(table(url), key=lambda r: r['DAY']):
        d = aemo_time(r['DAY']).date(); mine = out[r['DUID']]
        cell = [number(r['PASAAVAILABILITY']), r.get('PASAUNITSTATE', ''), number(r.get('PASARECALLTIME'))]
        if mine and mine[-1][2:] == cell and mine[-1][1] == str(d): mine[-1][1] = str(d + DAY)
        else: mine.append([str(d), str(d + DAY), *cell])
    return out


# ---- Live output ----

def read_output(state, now):
    """Collect the last day of output, then note every unit that started or stopped."""
    files, have = listing('Dispatch_SCADA'), state['samples']
    since, recent = f'{now - DAY:%Y%m%d%H%M}', set(list(files)[-36:])
    want = [s for s in files if s >= since and s not in have and (s in recent or s.endswith('0'))]

    def one(run):
        try: got = {r['DUID']: number(r['SCADAVALUE']) for r in table(files[run])}
        except Exception as e: print(f'Skipped {run}: {e}'); return None
        return [None if got.get(u.id) is None else round(got[u.id], 1) for u in UNITS] if got else None
    with ThreadPoolExecutor(8) as pool:
        for run, row in zip(want, pool.map(one, want)):
            if row: have[run] = row
    for run in [s for s in have if s < since]: del have[run]
    if not have: raise ValueError('No output could be read')

    for run in sorted(s for s in have if s > state['read_to']):
        for u, mw in zip(UNITS, have[run]):
            if mw is None: continue
            me, on = state['units'].setdefault(u.id, {}), mw >= ON
            me.setdefault('on', on)
            if on == me['on']: me.pop('turn', None)
            elif 'turn' not in me: me['turn'] = run  # one odd reading is not a change, two in a row are
            else:
                me.update(on=on, since=iso(stamp_time(me.pop('turn'))), since_day=False)
                if u.fuel != 'Pumped hydro': record(state, me['since'], u.id, 'back online' if on else 'went offline')
        state['read_to'] = run


def record(state, at, unit, text):
    state['log'].insert(0, {'at': at, 'unit': unit, 'name': NAME[unit], 'text': text}); state['new'].append(state['log'][0])


# ---- What AEMO lists as available ----

def read_outlook(state, now, problems):
    """Keep the newest pre-dispatch, short term and medium term files, fetching only what has changed."""
    def refresh(key, files, run, reader):
        if (state.get(key) or {}).get('run') != run: state[key] = {'run': run, 'units': reader(files[run])}
    for key, folder, gap in (('pd', 'PDPASA_DUIDAvailability', 25), ('st', 'STPASA_DUIDAvailability', 55)):
        try:
            if now - stamp_time((state.get(key) or {}).get('run', '200001010000')) > dt.timedelta(minutes=gap):
                files = listing(folder); refresh(key, files, list(files)[-1], half_hours)
        except Exception as e: problems.append(f'{folder}: {e}')
    try:
        if now - moment(state.get('mt_checked', '2000-01-01T00:00+10:00')) > dt.timedelta(minutes=50):
            files = listing('MTPASA_DUIDAvailability')
            refresh('mt', files, list(files)[-1], days)
            # A run covers the days from the next Sunday on, so this week's days are in the last run before this week.
            sunday = (now - DAY * ((now.weekday() + 1) % 7)).strftime('%Y%m%d0000')
            refresh('week', files, [r for r in files if r < sunday][-1], days)
            state['mt_checked'] = iso(now)
    except Exception as e: problems.append(f'MTPASA_DUIDAvailability: {e}')


Part = collections.namedtuple('Part', 'start end available offered recall exact')


def day_list(unit, state):
    new = ((state.get('mt') or {}).get('units') or {}).get(unit, [])
    old = ((state.get('week') or {}).get('units') or {}).get(unit, [])
    first = new[0][0] if new else '9999'
    return [[a, min(b, first), *rest] for a, b, *rest in old if a < first] + new


def timeline(unit, state, now, daily):
    """What is listed as available from now on: half hours for the coming week, then days."""
    parts = []
    for key, stale in (('pd', 6), ('st', 12)):
        saved = state.get(key)
        if not saved or now - stamp_time(saved['run']) > HOUR * stale: continue
        for a, b, offered, available, recall in saved['units'].get(unit, []):
            a = max(moment(a), parts[-1].end if parts else now); b = moment(b)
            if b > a and available is not None: parts.append(Part(a, b, available, offered, recall, True))
    first, last = (parts[0].start, parts[-1].end) if parts else (None, None)
    for a, b, available, _, _ in daily:
        a, b = max(day_start(a), now), day_start(b)
        for x, y in ((a, b),) if first is None else ((a, min(b, first)), (max(a, last), b)):
            if y > x and available is not None: parts.append(Part(x, y, available, None, None, False))
    return sorted(parts, key=lambda p: p.start)


def label_at(daily, t):
    d = str((t - HOUR * 4).date())
    return next((label for a, b, _, label, _ in daily if a <= d < b), '')


def usual(daily, t, cap):
    """The unit's normal availability at that time of year: the nearest day AEMO lists with no derating."""
    d = (t - HOUR * 4).date(); best = None
    for a, b, mw, label, _ in daily:
        if label != 'NODERATINGS' or not mw: continue
        a, b = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
        away = (a - d).days if d < a else (d - b).days + 1 if d >= b else 0
        if best is None or away < best[0]: best = (away, mw)
    return best[1] if best else cap


def level(part, u, daily):
    label = label_at(daily, part.start)
    if label == 'RETIRED' and not part.exact: return 'retired'
    if part.available < ON: return 'reserve' if label in ('INACTIVERESERVE', 'MOTHBALLED') else 'out'
    if u.fuel == 'Coal' and part.offered is not None and part.offered < ON: return 'reserve'
    return 'limited' if usual(daily, part.start, u.cap) - part.available >= CUT else 'ok'


def windows(u, parts, daily, now):
    """Join the timeline into spells of out, limited, in reserve and retired."""
    out, edge = [], max((p.end for p in parts if p.exact), default=now)
    for p in parts:
        lv, label = level(p, u, daily), label_at(daily, p.start)
        kind, sharp = next((v for k, v in KIND.items() if label.endswith(k)), None), p.exact and p.end < edge
        w = out[-1] if out else None
        if w and w['level'] == lv and p.start - w['end'] <= HOUR: w.update(end=p.end, exact_end=sharp, low=min(w['low'], p.available), kind=w['kind'] or kind)
        else: out.append({'unit': u.id, 'level': lv, 'start': p.start, 'end': p.end, 'exact_start': p.exact, 'exact_end': sharp, 'low': p.available, 'kind': kind, 'full': None})
    for a, b in zip(out, out[1:]):
        # A few hours of rising output after a unit returns is part of the return, not a new restriction.
        if a['level'] in ('out', 'reserve') and b['level'] == 'limited' and b['end'] - b['start'] < DAY * 3: a['full'] = b['end']; b['level'] = 'ok'
    end = parts[-1].end if parts else None
    keep = []
    for w in out:
        long = w['end'] - w['start']
        if w['level'] == 'ok' or w['level'] == 'limited' and long < HOUR * 2: continue
        if w['level'] == 'reserve' and long < DAY and w['start'] > now: continue
        w['open'] = w['end'] == end; keep.append(w)
    return keep


def written(t, exact): return iso(t) if exact else str((t - HOUR * 4).date())


# ---- Put it together ----

def follow(state, found, now):
    """Carry each spell's history from run to run, and note new outages and moved return dates."""
    old, state['spells'], used = state['spells'], [], set()
    say = lambda s: 'further notice' if not s else f'{moment(s).day} {moment(s):%b %Y}' if moment(s).year != now.year else f'{moment(s).day} {moment(s):%b}'
    for w in found:
        start, back = written(w['start'], w['exact_start']), None if w['open'] else written(w['end'], w['exact_end'])
        far = back or '9999-12-31'
        i = next((i for i, s in enumerate(old) if i not in used and s['unit'] == w['unit'] and s['level'] == w['level']
                  and s['from'][:10] <= far[:10] and start[:10] <= (s['back'] or '9999-12-31')[:10]), None)
        near, big = w['start'] < now + DAY * 60, w['level'] == 'out' or w['end'] - w['start'] >= DAY
        if i is None:
            s = {'unit': w['unit'], 'level': w['level'], 'from': start, 'first_seen': iso(now)[:10], 'first_back': back, 'told': back}
            if near and big and w['level'] in ('out', 'limited') and not state['first_run']:
                what = 'outage listed' if w['level'] == 'out' else f"limit of {w['low']:.0f} MW listed"
                record(state, iso(now), w['unit'], f'{what}, {say(start)} ' + (f'to {say(back)}' if back else 'with no end date'))
        else:
            used.add(i); s = dict(old[i])
            if w['start'] > now: s['from'] = start  # a spell under way keeps the start it was first seen with
            if (s['told'] or '9999')[:10] != far[:10] and near and big and w['level'] in ('out', 'limited', 'reserve'):
                record(state, iso(now), w['unit'], f"return date moved from {say(s['told'])} to {say(back)}"); s['told'] = back
            elif not near: s['told'] = back
        s.update(back=back, full=w['full'] and iso(w['full']), low=round(w['low']), kind=w['kind'])
        state['spells'].append(s)
    for i, s in enumerate(old):
        if i not in used and s['level'] == 'out' and iso(now)[:10] < s['from'][:10] < iso(now + DAY * 60)[:10]:
            record(state, iso(now), s['unit'], f"outage of {say(s['from'])} to {say(s['back'])} is no longer listed")


def status(u, me, mw, parts, spells, daily, now):
    """One word for the unit now, and when that is due to change."""
    here = parts[0] if parts and parts[0].start <= now + HALF else None
    spell = lambda lv: next((s for s in spells if s['level'] == lv and s['from'][:10] <= str(now.date()) and moment(s['from']).replace(tzinfo=AEST) <= now + HALF), None)
    if me.get('on'):
        s = spell('limited')
        return {'status': 'limited', 'back': s['back'], 'low': s['low'], 'kind': s['kind'], 'first_back': s['first_back'], 'from': s['from']} if s else {'status': 'running'}
    if here and level(here, u, daily) == 'out':
        s = spell('out') or {}
        return {'status': 'out', 'back': s.get('back'), 'full': s.get('full'), 'kind': s.get('kind'), 'first_back': s.get('first_back')}
    offers = lambda p: (p.offered or 0) if p.exact else p.available
    offered = next((p for p in parts if offers(p) >= ON), None)
    waiting = offered and offered.start > now + HALF
    out = {'status': 'standby' if u.fuel != 'Coal' else 'reserve' if waiting or not offered else 'off', 'recall': here.recall if here and here.recall and here.recall < 2400 else None}
    if waiting:
        out['back'] = written(offered.start, offered.exact)
        full = u.fuel == 'Coal' and next((p for p in parts if p.start > offered.start and usual(daily, p.start, u.cap) - offers(p) < CUT), None)
        if full and full.start - offered.start < DAY * 3: out['full'] = written(full.start, full.exact)
    return out


def main(out, history=None):
    out, now, problems = pathlib.Path(out), dt.datetime.now(AEST), []
    load = lambda p: json.loads(p.read_text()) if p.exists() else None
    state = load(out / 'state.json')
    first_run = state is None
    if first_run: state = load(pathlib.Path(__file__).with_name('seed.json')) or {}
    for key, empty in (('samples', {}), ('units', {}), ('log', []), ('spells', []), ('read_to', '')): state.setdefault(key, empty)
    state.update(new=[], first_run=first_run)

    try: read_output(state, now)
    except Exception as e: problems.append(f'Dispatch_SCADA: {e}')
    read_outlook(state, now, problems)
    for p in problems: print('::warning::' + p)
    if not state['samples'] or not state.get('mt'): sys.exit('AEMO could not be read, and nothing is saved from before.')

    runs = sorted(state['samples']); last = runs[-1]
    fresh = [r for r in runs if stamp_time(last) - stamp_time(r) <= HALF]
    shown = [r for r in runs if r[-2:] in ('00', '20', '40')]
    plan, found = {}, []
    for u in UNITS:
        daily = day_list(u.id, state); parts = timeline(u.id, state, now, daily)
        plan[u.id] = (daily, parts); found += windows(u, parts, daily, now)
    follow(state, found, now)

    units = []
    for i, u in enumerate(UNITS):
        daily, parts = plan[u.id]; me = state['units'].get(u.id, {})
        mw = next((state['samples'][r][i] for r in reversed(fresh) if state['samples'][r][i] is not None), None)
        cap = max([u.cap] + [d[2] for d in daily if d[2]])
        units.append({'id': u.id, 'name': NAME[u.id], 'station': u.station, 'no': u.no, 'state': u.state, 'fuel': u.fuel, 'cap': round(cap), 'mw': None if mw is None else round(mw),
                      'since': me.get('since'), 'since_day': me.get('since_day', False), **status(u, me, mw, parts, [s for s in state['spells'] if s['unit'] == u.id], daily, now),
                      'trace': [None if state['samples'][r][i] is None else round(state['samples'][r][i]) for r in shown]})
    latest = {'checked': iso(now), 'output_at': iso(stamp_time(last)), 'outlook_at': iso(stamp_time((state.get('pd') or state['mt'])['run'])), 'days_at': iso(stamp_time(state['mt']['run'])),
              'trace_from': iso(stamp_time(shown[0])) if shown else None, 'units': units,
              'spells': sorted(({**s, 'name': NAME[s['unit']]} for s in state['spells']), key=lambda s: (s['from'], s['unit'])), 'log': state['log'][:60]}
    state['log'] = state['log'][:60]
    if history and state['new']:
        path = pathlib.Path(history); fresh_file = not path.exists()
        with path.open('a', newline='') as f:
            w = csv.writer(f)
            if fresh_file: w.writerow(['time_aest', 'unit', 'name', 'event'])
            w.writerows([e['at'], e['unit'], e['name'], e['text']] for e in reversed(state['new']))
    changes = [f"{e['name']} {e['text']}" for e in state['new']]
    del state['new'], state['first_run']
    out.mkdir(parents=True, exist_ok=True)
    (out / 'latest.json').write_text(json.dumps(latest, ensure_ascii=False, separators=(',', ':')))
    (out / 'state.json').write_text(json.dumps(state, ensure_ascii=False, separators=(',', ':')))
    print(f"Output at {last}, outlook at {(state.get('pd') or {}).get('run')}, days at {state['mt']['run']}. Changes: {'; '.join(changes) or 'none'}")
    if now - stamp_time(last) > HOUR * 6: sys.exit('AEMO output has not updated for more than six hours.')


if __name__ == '__main__':
    main(*sys.argv[1:])
