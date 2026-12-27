"""Checks the refresh against small made-up AEMO files. Run: python3 -m unittest discover tests"""
import datetime as dt, io, json, pathlib, sys, tempfile, unittest, zipfile
sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / 'scripts'))
import refresh as R

T = lambda s: dt.datetime.strptime(s, '%Y-%m-%d %H:%M').replace(tzinfo=R.AEST)
# id, station id, station name, state, kind, class, fuel, MW, MWh
REGISTER = [x.split('|') for x in '''
BW03|BAYSW|Bayswater Power Station|NSW1|GENERATOR|SCHEDULED|Black coal|685|
BW04|BAYSW|Bayswater Power Station|NSW1|GENERATOR|SCHEDULED|Black coal|685|
ER01|ERARING|ERARING POWER STATION|NSW1|GENERATOR|SCHEDULED|Black coal|720|
VP6|VP|Vales Point "B" Power Station|NSW1|GENERATOR|SCHEDULED|Black coal|660|
CALL_B_1|CALLIDE|Callide Power Station|QLD1|GENERATOR|SCHEDULED|Black coal|350|
CPP_3|CALLIDEC|CALLIDE C NETT OFF|QLD1|GENERATOR|SCHEDULED|Black coal|466|
KPP_1|KOGANCK|Kogan Creek Power Station|QLD1|GENERATOR|SCHEDULED|Black coal|744|
SWAN_E|SWANBANK|Swanbank B Power Station & Swanbank E Gas Turbine|QLD1|GENERATOR|SCHEDULED|Natural Gas (Pipeline)|385|
TORRB2|TORRIS|TORRENS ISLAND POWER STATION|SA1|GENERATOR|SCHEDULED|Natural Gas (Pipeline)|210|
LGAPBS1|LGAP|Lincoln Gap Wind Farm|SA1|BIDIRECTIONAL|SCHEDULED|Battery Storage|9|10
LGAPWF1|LGAP|Lincoln Gap Wind Farm|SA1|GENERATOR|SEMI-SCHEDULED|Wind|123|
LGAPWF2|LGAP|Lincoln Gap Wind Farm|SA1|GENERATOR|SEMI-SCHEDULED|Wind|85|
WDBESS1|WDBESS|Western Downs Battery Energy Storage System (BESS)|QLD1|BIDIRECTIONAL|SCHEDULED|Battery Storage|255|510
PUMP1|WIVENHOE|WIVENHOE POWER STATION|QLD1|LOAD|SCHEDULED|Hydro|245|
DG_NSW1|DG_NSW1|NSW1 Dummy Generator|NSW1|GENERATOR|SCHEDULED||3000|'''.split('\n')[1:]]
FULL = {r[0]: float(r[7]) for r in REGISTER}
FIRM = {r[0] for r in REGISTER if r[5] == 'SCHEDULED' and r[4] != 'LOAD'}


class Aemo:
    """A stand-in for AEMO's website, holding the files it would show at one moment."""
    def __init__(self): self.files = {}
    def add(self, folder, name, head, rows):
        body, quote = io.BytesIO(), lambda v: '"' + v.replace('"', '""') + '"' if isinstance(v, str) else str(v)
        lines = ['C,x'] + ['I,A,B,1,' + ','.join(head)] + ['D,A,B,1,' + ','.join(map(quote, r)) for r in rows]
        with zipfile.ZipFile(body, 'w') as z: z.writestr('x.CSV', '\r\n'.join(lines) + '\r\n')
        self.files.setdefault(folder, {})[name] = body.getvalue()
    def current(self, folder, name, run, head, rows): self.add(R.ROOT + folder + '/', f'PUBLIC_{name}_{run:%Y%m%d%H%M}_0000000000000001.zip', head, rows)
    def output(self, t, mw): self.current('Dispatch_SCADA', 'DISPATCHSCADA', t, ['SETTLEMENTDATE', 'DUID', 'SCADAVALUE'], [(f'{t:%Y/%m/%d %H:%M:%S}', u, v) for u, v in mw.items()])
    def hours(self, kind, run, first, last, cell):
        rows, t = [], first + R.HALF
        while t <= last: rows += [(u, f'{t:%Y/%m/%d %H:%M:%S}', *(cell(u, t - R.HALF) if u in FIRM else (50, '', ''))) for u in FULL]; t += R.HALF
        self.current(f'{kind}_DUIDAvailability', f'{kind}_DUIDAVAILABILITY', run, ['DUID', 'INTERVAL_DATETIME', 'GENERATION_MAX_AVAILABILITY', 'GENERATION_PASA_AVAILABILITY', 'GENERATION_RECALL_PERIOD'], rows)
    def days(self, run, first, count, cell):
        rows = [(f'{d:%Y/%m/%d %H:%M:%S}', u, *cell(u, str(d.date()))) for d in (first + R.DAY * n for n in range(count)) for u in sorted(FIRM)]
        self.current('MTPASA_DUIDAvailability', 'MTPASADUIDAVAILABILITY', run, ['DAY', 'DUID', 'PASAAVAILABILITY', 'PASAUNITSTATE', 'PASARECALLTIME'], rows)
    def register(self, month):
        tables = {
            'DUDETAILSUMMARY': (['DUID', 'START_DATE', 'END_DATE', 'DISPATCHTYPE', 'REGIONID', 'STATIONID', 'PARTICIPANTID', 'SCHEDULE_TYPE'], [(r[0], '2020/01/01 00:00:00', '2999/12/31 00:00:00', r[4], r[3], r[1], 'AGL', r[5]) for r in REGISTER]),
            'DUDETAIL': (['EFFECTIVEDATE', 'DUID', 'VERSIONNO', 'REGISTEREDCAPACITY', 'MAXCAPACITY', 'MAXSTORAGECAPACITY'], [('2020/01/01 00:00:00', r[0], '1', r[7], r[7], r[8]) for r in REGISTER]),
            'STATION': (['STATIONID', 'STATIONNAME'], sorted({(r[1], r[2]) for r in REGISTER})),
            'PARTICIPANT': (['PARTICIPANTID', 'NAME', 'LASTCHANGED'], [('AGL', 'AGL Macquarie Pty Limited', '2020/01/01 00:00:00')]),
            'GENUNITS': (['GENSETID', 'CO2E_ENERGY_SOURCE', 'MAXSTORAGECAPACITY'], [(r[0], r[6], r[8]) for r in REGISTER]),
            'DUALLOC': (['EFFECTIVEDATE', 'VERSIONNO', 'DUID', 'GENSETID'], [('2020/01/01 00:00:00', '1', r[0], r[0]) for r in REGISTER])}
        for name, (head, rows) in tables.items(): self.add(R.ARCHIVE.format(month), f'PUBLIC_ARCHIVE%23{name}%23FILE01%23{month:%Y%m}010000.zip', head, rows)
    def get(self, url):
        folder, name = url.rsplit('/', 1); files = self.files[folder + '/']
        return files[name] if name else ''.join(f'<A HREF="{n}">{n}</A>' for n in files).encode()


class Refresh(unittest.TestCase):
    def setUp(self): self.dir = pathlib.Path(tempfile.mkdtemp()); (self.dir / 'state.json').write_text('{"version": 2}')
    def run_at(self, now, site):
        R.get = site.get
        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz=None): return now.astimezone(tz)
        real, R.dt.datetime = R.dt.datetime, Clock
        try: R.main(self.dir, self.dir / 'history.csv')
        finally: R.dt.datetime = real
        read = lambda name: json.loads((self.dir / name).read_text())
        self.now, self.spells, self.traces, self.units = read('now.json'), read('outages.json')['spells'], read('traces.json'), {u['id']: u for u in read('units.json')['units']}
        return self.now['units']
    def site(self, now, mw=None, hours=None, days=None, extra=None):
        """Everything running normally unless told otherwise."""
        s, mw = Aemo(), mw or {}
        for n in range(36):
            t = now - dt.timedelta(minutes=5 * n)
            s.output(t, {**{u: c - 5 for u, c in FULL.items()}, **{u: f(t) for u, f in mw.items()}, **(extra or {})})
        cell = lambda u, t: (hours or {}).get(u, lambda t: None)(t) or (FULL[u], FULL[u], 24000)
        day = lambda u, d: (days or {}).get(u, lambda d: None)(d) or (FULL[u], 'NODERATINGS', '')
        cut = (now + R.DAY).replace(hour=4, minute=0) + R.DAY; sunday = (now - R.DAY * ((now.weekday() + 1) % 7)).replace(hour=0, minute=0)
        s.hours('PDPASA', now, now - R.HALF, cut, cell); s.hours('STPASA', now.replace(minute=0), cut, cut + R.DAY * 6, cell)
        s.days(sunday - R.HOUR * 6, sunday, 200, day); s.days(now.replace(hour=9, minute=0), sunday + R.DAY * 7, 200, day)
        s.register((now.replace(day=1) - R.DAY).replace(day=1))
        return s
    def spell(self, unit, level='out'): return [(s['from'], s.get('back'), s.get('kind')) for s in self.spells if (s['unit'], s['level']) == (unit, level)]

    def test_all_running(self):
        now = T('2026-11-04 12:00'); u = self.run_at(now, self.site(now))
        self.assertEqual({x['status'] for x in u.values()}, {'running'}); self.assertEqual(self.spells, []); self.assertEqual(self.now['log'], [])
        self.assertNotIn('PUMP1', u); self.assertNotIn('DG_NSW1', u)

    def test_register(self):
        now = T('2026-11-04 12:00'); u = self.run_at(now, self.site(now, extra={'NEWWF1': 40})); names = {i: f"{x['station']} {x['no']}".strip() for i, x in self.units.items()}
        self.assertEqual([names[i] for i in ('BW03', 'ER01', 'VP6', 'CALL_B_1', 'CPP_3', 'SWAN_E', 'TORRB2')], ['Bayswater 3', 'Eraring', 'Vales Point', 'Callide B1', 'Callide C3', 'Swanbank E', 'Torrens Island'])
        self.assertEqual([names[i] for i in ('LGAPBS1', 'LGAPWF2', 'WDBESS1')], ['Lincoln Gap Wind Farm Battery', 'Lincoln Gap Wind Farm Wind 2', 'Western Downs Battery'])
        b = self.units['WDBESS1']; self.assertEqual((b['fuel'], b['mwh'], b['state'], b['owner'], b['cap']), ('Battery', 510, 'QLD', 'AGL Macquarie', 255))
        self.assertEqual((self.units['NEWWF1']['class'], u['NEWWF1']['status']), ('New', 'running'))

    def test_trip_then_slip_then_return(self):
        now = T('2026-11-04 12:00'); self.run_at(now, self.site(now))
        trip, back = T('2026-11-04 12:10'), T('2026-11-06 15:00')
        later = T('2026-11-04 13:00'); off = lambda t: 0 if t >= trip else 680
        u = self.run_at(later, self.site(later, {'BW03': off}, {'BW03': lambda t: (0, 0, 0) if t < back else None}))['BW03']
        self.assertEqual((u['status'], u['back'], u['since']), ('out', '2026-11-06T15:00+10:00', '2026-11-04T12:10+10:00'))
        self.assertEqual([e['text'] for e in self.now['log']], ['outage listed, 4 Nov to 6 Nov', 'went offline'])
        # The return moves past the coming week, so it comes from the daily list.
        later = T('2026-11-05 13:00'); gone = lambda t: (0, 0, 0)
        u = self.run_at(later, self.site(later, {'BW03': lambda t: 0}, {'BW03': gone}, {'BW03': lambda d: (0, 'OUTAGEUNPLANFORCED', '') if d < '2026-11-20' else None}))['BW03']
        self.assertEqual((u['status'], u['back'], u['first_back'], u['kind']), ('out', '2026-11-20', '2026-11-06T15:00+10:00', 'forced'))
        self.assertEqual(self.now['log'][0]['text'], 'return date moved from 6 Nov to 20 Nov')
        later = T('2026-11-18 13:00')
        u = self.run_at(later, self.site(later, {'BW03': lambda t: 0 if t < T('2026-11-18 12:40') else 90}))['BW03']
        self.assertEqual((u['status'], u['since']), ('running', '2026-11-18T12:40+10:00')); self.assertEqual(self.now['log'][0]['text'], 'back online')
        self.assertEqual(len((self.dir / 'history.csv').read_text().splitlines()), 1 + len(self.now['log']))

    def test_one_odd_reading_is_not_a_trip(self):
        now = T('2026-11-04 12:00'); u = self.run_at(now, self.site(now, {'VP6': lambda t: 0 if t == T('2026-11-04 11:30') else 600}))
        self.assertEqual(u['VP6']['status'], 'running'); self.assertEqual(self.now['log'], [])

    def test_reserve_unit_with_a_slow_start(self):
        now = T('2026-11-04 12:00'); start, full = T('2026-11-05 16:00'), T('2026-11-06 05:00')
        plan = lambda t: (0, 700, 120) if t < start else (210, 210, 0) if t < full else None
        u = self.run_at(now, self.site(now, {'ER01': lambda t: 0}, {'ER01': plan}))['ER01']
        self.assertEqual((u['status'], u['back'], u['full'], u['recall']), ('reserve', '2026-11-05T16:00+10:00', '2026-11-06T05:00+10:00', 120))
        self.assertEqual([s['level'] for s in self.spells], ['reserve'])

    def test_limited_and_planned(self):
        now = T('2026-11-04 12:00')
        days = {'KPP_1': lambda d: (320, 'DERATINGUNPLANFORCED', '') if d < '2027-01-28' else None, 'VP6': lambda d: (0, 'OUTAGEPLANBASIC', 32) if '2027-02-25' <= d < '2027-03-29' else None}
        u = self.run_at(now, self.site(now, {'KPP_1': lambda t: 340}, {'KPP_1': lambda t: (320, 320, 24000)}, days))
        self.assertEqual((u['KPP_1']['status'], u['KPP_1']['back'], u['KPP_1']['low']), ('limited', '2027-01-28', 320))
        self.assertEqual(self.spell('VP6'), [('2027-02-25', '2027-03-29', 'planned')])

    def test_idle_gas_mothballed_and_battery(self):
        now = T('2026-11-04 12:00')
        mw = {'SWAN_E': lambda t: .2, 'TORRB2': lambda t: 0, 'WDBESS1': lambda t: -120, 'LGAPBS1': lambda t: 0, 'LGAPWF1': lambda t: 0}
        hours = {'SWAN_E': lambda t: (0, 350, 24) if t < T('2026-11-05 14:00') else None, 'TORRB2': lambda t: (0, 0, 0)}
        u = self.run_at(now, self.site(now, mw, hours, {'TORRB2': lambda d: (0, 'MOTHBALLED', 90)}))
        self.assertEqual((u['SWAN_E']['status'], u['SWAN_E']['back']), ('standby', '2026-11-05T14:00+10:00'))
        self.assertEqual([u[i]['status'] for i in ('TORRB2', 'WDBESS1', 'LGAPBS1', 'LGAPWF1')], ['mothballed', 'charging', 'idle', 'idle'])

    def test_traces_keep_one_day(self):
        now = T('2026-11-04 12:00'); self.run_at(now, self.site(now)); later = T('2026-11-05 11:00'); self.run_at(later, self.site(later, {'BW03': lambda t: 100}))
        self.assertTrue(all(len(line) == len(self.traces['at']) for line in self.traces['mw'].values())); self.assertGreaterEqual(self.traces['at'][0], '202611041100')
        self.assertEqual((self.traces['mw']['BW03'][0], self.traces['mw']['BW03'][-1]), (680, 100))

    def test_looks_back_once_for_outages_already_under_way(self):
        now = T('2026-11-04 12:00'); gone = lambda t: (0, 0, 0)  # a Wednesday
        plan = lambda first, back: {'BW03': lambda d: (0, 'OUTAGEUNPLANFORCED', '') if first <= d < back else None}
        site = self.site(now, {'BW03': lambda t: 0}, {'BW03': gone}, plan('2026-10-14', '2026-12-20'))
        for sunday, first, back in (('2026-10-25', '2026-10-14', '2026-12-06'), ('2026-10-18', '2026-10-14', '2026-11-29'), ('2026-10-11', '2026-10-14', '2026-11-01'), ('2026-10-04', '2027-01-01', '2027-01-02')):
            f = plan(first, back); site.days(T(sunday + ' 00:00') - R.HOUR * 6, T(sunday + ' 00:00'), 120, lambda u, d: f.get(u, lambda d: None)(d) or (FULL[u], 'NODERATINGS', ''))
        u = self.run_at(now, site)['BW03']; self.assertEqual((u['status'], u['from'], u['back'], u['first_back']), ('out', '2026-10-14', '2026-12-20', '2026-11-01'))

    def test_first_version_is_carried_over(self):
        now = T('2026-11-04 12:00')
        (self.dir / 'state.json').write_text(json.dumps({'samples': {'x': 1}, 'pd': {'run': 'x'}, 'read_to': '202611041100', 'units': {'BW03': {'on': False, 'since': '2026-10-01T00:00+10:00'}}, 'spells': [], 'log': [{'at': '2026-10-01', 'unit': 'BW03', 'name': 'Bayswater 3', 'text': 'went offline'}]}))
        u = self.run_at(now, self.site(now, {'BW03': lambda t: 0 if t < T('2026-11-04 11:20') else 300}))['BW03']
        self.assertEqual((u['status'], u['since'], [e['text'] for e in self.now['log']]), ('running', '2026-11-04T11:20+10:00', ['back online', 'went offline']))


if __name__ == '__main__': unittest.main()
