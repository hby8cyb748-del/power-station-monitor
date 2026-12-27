"""Checks the refresh against small made-up AEMO files. Run: python3 -m unittest discover tests"""
import datetime as dt, io, json, pathlib, sys, tempfile, unittest, zipfile
sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / 'scripts'))
import refresh as R

T = lambda s: dt.datetime.strptime(s, '%Y-%m-%d %H:%M').replace(tzinfo=R.AEST)
FULL = {u.id: u.cap for u in R.UNITS}


class Aemo:
    """A stand-in for AEMO's website, holding the files it would show at one moment."""
    def __init__(self): self.files = {}
    def add(self, folder, name, run, head, rows):
        body = io.BytesIO(); lines = ['C,x'] + ['I,A,B,1,' + ','.join(head)] + ['D,A,B,1,' + ','.join(map(str, r)) for r in rows]
        with zipfile.ZipFile(body, 'w') as z: z.writestr('x.CSV', '\r\n'.join(lines) + '\r\n')
        self.files.setdefault(folder, {})[f'PUBLIC_{name}_{run:%Y%m%d%H%M}_0000000000000001.zip'] = body.getvalue()
    def output(self, t, mw): self.add('Dispatch_SCADA', 'DISPATCHSCADA', t, ['SETTLEMENTDATE', 'DUID', 'SCADAVALUE'], [(f'"{t:%Y/%m/%d %H:%M:%S}"', u, v) for u, v in mw.items()])
    def hours(self, kind, run, first, last, cell):
        rows, t = [], first + R.HALF
        while t <= last:
            rows += [(u, f'"{t:%Y/%m/%d %H:%M:%S}"', *cell(u, t - R.HALF)) for u in FULL]; t += R.HALF
        self.add(f'{kind}_DUIDAvailability', f'{kind}_DUIDAVAILABILITY', run, ['DUID', 'INTERVAL_DATETIME', 'GENERATION_MAX_AVAILABILITY', 'GENERATION_PASA_AVAILABILITY', 'GENERATION_RECALL_PERIOD'], rows)
    def days(self, run, first, count, cell):
        rows = [(f'"{d:%Y/%m/%d %H:%M:%S}"', u, *cell(u, str(d.date()))) for d in (first + R.DAY * n for n in range(count)) for u in FULL]
        self.add('MTPASA_DUIDAvailability', 'MTPASADUIDAVAILABILITY', run, ['DAY', 'DUID', 'PASAAVAILABILITY', 'PASAUNITSTATE', 'PASARECALLTIME'], rows)
    def get(self, url):
        folder, name = url[len(R.ROOT):].split('/')
        return self.files[folder][name] if name else ''.join(f'<A HREF="{n}">{n}</A>' for n in self.files[folder]).encode()


class Refresh(unittest.TestCase):
    def setUp(self): self.dir = pathlib.Path(tempfile.mkdtemp()); (self.dir / 'state.json').write_text('{}')
    def run_at(self, now, site):
        R.get = site.get
        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz=None): return now.astimezone(tz)
        real, R.dt.datetime = R.dt.datetime, Clock
        try: R.main(self.dir, self.dir / 'history.csv')
        finally: R.dt.datetime = real
        self.latest = json.loads((self.dir / 'latest.json').read_text()); return {u['id']: u for u in self.latest['units']}
    def site(self, now, mw=None, hours=None, days=None):
        """Everything running normally unless told otherwise. `now` is on a Wednesday."""
        s, mw = Aemo(), mw or {}
        for n in range(36): t = now - dt.timedelta(minutes=5 * n); s.output(t, {**{u: c - 5 for u, c in FULL.items()}, **{u: f(t) for u, f in mw.items()}})
        cell = lambda u, t: (hours or {}).get(u, lambda t: None)(t) or (FULL[u], FULL[u], 24000)
        day = lambda u, d: (days or {}).get(u, lambda d: None)(d) or (FULL[u], 'NODERATINGS', '')
        cut = (now + R.DAY).replace(hour=4, minute=0) + R.DAY; sunday = (now - R.DAY * ((now.weekday() + 1) % 7)).replace(hour=0, minute=0)
        s.hours('PDPASA', now, now - R.HALF, cut, cell); s.hours('STPASA', now.replace(minute=0), cut, cut + R.DAY * 6, cell)
        s.days(sunday - R.HOUR * 6, sunday, 200, day); s.days(now.replace(hour=9, minute=0), sunday + R.DAY * 7, 200, day)
        return s

    def test_all_running(self):
        now = T('2026-11-04 12:00'); u = self.run_at(now, self.site(now))
        self.assertEqual({x['status'] for x in u.values()}, {'running'}); self.assertEqual(self.latest['spells'], []); self.assertEqual(self.latest['log'], [])

    def test_trip_then_slip_then_return(self):
        now = T('2026-11-04 12:00'); self.run_at(now, self.site(now))
        trip, back = T('2026-11-04 12:10'), T('2026-11-06 15:00')
        later = T('2026-11-04 13:00'); off = lambda t: 0 if t >= trip else 680
        u = self.run_at(later, self.site(later, {'BW03': off}, {'BW03': lambda t: (0, 0, 0) if t < back else None}))['BW03']
        self.assertEqual((u['status'], u['back'], u['since']), ('out', '2026-11-06T15:00+10:00', '2026-11-04T12:10+10:00'))
        self.assertEqual([e['text'] for e in self.latest['log']], ['outage listed, 4 Nov to 6 Nov', 'went offline'])
        # The return moves past the coming week, so it comes from the daily list.
        later = T('2026-11-05 13:00'); gone = lambda t: (0, 0, 0)
        u = self.run_at(later, self.site(later, {'BW03': lambda t: 0}, {'BW03': gone}, {'BW03': lambda d: (0, 'OUTAGEUNPLANFORCED', '') if d < '2026-11-20' else None}))['BW03']
        self.assertEqual((u['status'], u['back'], u['first_back'], u['kind']), ('out', '2026-11-20', '2026-11-06T15:00+10:00', 'forced'))
        self.assertEqual(self.latest['log'][0]['text'], 'return date moved from 6 Nov to 20 Nov')
        later = T('2026-11-18 13:00')
        u = self.run_at(later, self.site(later, {'BW03': lambda t: 0 if t < T('2026-11-18 12:40') else 90}))['BW03']
        self.assertEqual((u['status'], u['since']), ('running', '2026-11-18T12:40+10:00')); self.assertEqual(self.latest['log'][0]['text'], 'back online')
        self.assertEqual(len((self.dir / 'history.csv').read_text().splitlines()), 1 + len(self.latest['log']))

    def test_one_odd_reading_is_not_a_trip(self):
        now = T('2026-11-04 12:00'); u = self.run_at(now, self.site(now, {'MP1': lambda t: 0 if t == T('2026-11-04 11:30') else 600}))
        self.assertEqual(u['MP1']['status'], 'running'); self.assertEqual(self.latest['log'], [])

    def test_reserve_unit_with_a_slow_start(self):
        now = T('2026-11-04 12:00'); start, full = T('2026-11-05 16:00'), T('2026-11-06 05:00')
        plan = lambda t: (0, 700, 120) if t < start else (210, 210, 0) if t < full else None
        u = self.run_at(now, self.site(now, {'ER01': lambda t: 0}, {'ER01': plan}))['ER01']
        self.assertEqual((u['status'], u['back'], u['full'], u['recall']), ('reserve', '2026-11-05T16:00+10:00', '2026-11-06T05:00+10:00', 120))
        self.assertEqual([s['level'] for s in self.latest['spells']], ['reserve'])

    def test_limited_and_planned(self):
        now = T('2026-11-04 12:00'); short = lambda t: (320, 320, 24000)
        days = {'KPP_1': lambda d: (320, 'DERATINGUNPLANFORCED', '') if d < '2027-01-28' else None, 'VP6': lambda d: (0, 'OUTAGEPLANBASIC', 32) if '2027-02-25' <= d < '2027-03-29' else None}
        u = self.run_at(now, self.site(now, {'KPP_1': lambda t: 340}, {'KPP_1': short}, days))
        self.assertEqual((u['KPP_1']['status'], u['KPP_1']['back'], u['KPP_1']['low']), ('limited', '2027-01-28', 320))
        self.assertIn(('VP6', 'out', '2027-02-25', '2027-03-29', 'planned'), [(s['unit'], s['level'], s['from'], s['back'], s['kind']) for s in self.latest['spells']])

    def test_idle_gas_unit(self):
        now = T('2026-11-04 12:00'); u = self.run_at(now, self.site(now, {'SWAN_E': lambda t: 0.2}, {'SWAN_E': lambda t: (0, 350, 24) if t < T('2026-11-05 14:00') else None}))['SWAN_E']
        self.assertEqual((u['status'], u['back']), ('standby', '2026-11-05T14:00+10:00'))


if __name__ == '__main__': unittest.main()
