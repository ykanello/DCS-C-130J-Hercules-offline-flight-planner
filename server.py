"""Local editor server for the DCS C-130J route database (user_data.db).

Run:  python server.py        (then open http://127.0.0.1:8130)

No third-party packages are needed. DCS paths are auto-detected and can be changed
on the page (Settings) or in config.json next to this file.
"""
import sqlite3, re, json, os, shutil, subprocess, time, webbrowser, glob, math
import urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get('PORT', '8130'))
CFG_FILE = os.path.join(HERE, 'config.json')
THREATS_FILE = os.path.join(HERE, 'threats.json')
HOLDS_FILE = os.path.join(HERE, 'holds.json')
DB = None            # path of user_data.db
TERRAINS = None      # path of <DCS>\Mods\terrains
_cache = {}

# ---- waypoint field positions inside the '|' separated entries of routes.main_pts ----
I_NAME, I_TYPE, I_LAT, I_LON, I_ALT1, I_SPD, I_ALT2 = 0, 1, 2, 3, 6, 4, 39


# ===================== route (de)serialising =====================
def parse(pts):
    out = []
    for w in re.findall(r'\(([^)]*)\)', pts or ''):
        f = w.split('|')
        out.append(dict(name=f[I_NAME].strip(), type=int(f[I_TYPE]), lat=float(f[I_LAT]), lon=float(f[I_LON]),
                        alt=int(f[I_ALT2]) if int(f[I_ALT2]) > 0 else (int(f[I_ALT1]) if int(f[I_ALT1]) > 0 else 0),
                        spd=int(f[I_SPD]), raw=w))
    return out


def build(wps):
    """Rebuild main_pts. Only fields that really changed are rewritten; everything else is kept byte for byte."""
    out = []
    tmpl = next((w['raw'] for w in wps if w['type'] == 0 and w.get('raw')), None)
    for w in wps:
        f = (w.get('raw') or tmpl).split('|')
        o = parse('(' + '|'.join(f) + ')')[0] if w.get('raw') else None
        if w['type'] == 0:
            if not o or w['name'][:6] != o['name']:
                f[I_NAME] = w['name'][:6].ljust(len(f[I_NAME]) if o else 0)
            if not o or abs(float(w['lat']) - o['lat']) > 1e-6: f[I_LAT] = '%9.5f' % float(w['lat'])
            if not o or abs(float(w['lon']) - o['lon']) > 1e-6: f[I_LON] = '%9.5f' % float(w['lon'])
            if not o or int(w['alt']) != o['alt']:
                a = int(w['alt']); f[I_ALT1] = str(a); f[I_ALT2] = str(a).rjust(5)
        sp = w.get('spd')
        sp = int(sp) if isinstance(sp, (int, float)) and sp == sp else -999
        if not o or sp != o['spd']: f[I_SPD] = str(sp if sp > 0 else -999)
        out.append('(' + '|'.join(f) + ')')
    return ','.join(out)


# ===================== DCS install / Saved Games discovery =====================
def load_cfg():
    try: return json.load(open(CFG_FILE, encoding='utf-8'))
    except (OSError, ValueError): return {}


def terrains_from(p):
    """p may be the DCS install folder or its Mods\\terrains folder."""
    p = (p or '').strip().strip('"')
    if not p: return None
    for c in (os.path.join(p, 'Mods', 'terrains'), p):
        if os.path.isdir(c) and any(os.path.isfile(os.path.join(c, d, 'beacons.lua')) for d in os.listdir(c)):
            return c
    return None


def dcs_candidates():
    out = []
    for d in 'CDEFGHIJKLMNOPQRSTUVWXYZAB':
        for pat in (d + r':\DCS World*', d + r':\Eagle Dynamics\DCS World*', d + r':\Games\DCS World*',
                    d + r':\Program Files\Eagle Dynamics\DCS World*',
                    d + r':\Program Files\Steam\steamapps\common\DCSWorld'):
            out += [c for c in glob.glob(pat) if terrains_from(c)]
    return out


def db_from(p):
    """p may be the Saved Games folder, the DCS.C130J folder, or user_data.db itself."""
    p = (p or '').strip().strip('"')
    if not p: return None
    if os.path.isfile(p): return p
    for c in (os.path.join(p, 'user_data.db'), os.path.join(p, 'DCS.C130J', 'user_data.db')):
        if os.path.isfile(c): return c
    return None


def saved_candidates():
    home = os.path.expanduser('~'); out = []
    for base in (os.path.join(home, 'Saved Games'), os.path.join(home, 'OneDrive', 'Saved Games')):
        out += glob.glob(os.path.join(base, '*C130J*', 'user_data.db'))
    return out


def apply_config(dcs_root='', saved=''):
    """Resolve both paths (blank = auto-detect) and update the globals. Returns a status dict."""
    global TERRAINS, DB
    _cache.clear()
    cands = dcs_candidates()
    TERRAINS = terrains_from(dcs_root or os.environ.get('DCS_ROOT', '')) or (terrains_from(cands[0]) if cands else None)
    DB = db_from(saved) or (saved_candidates() or [None])[0]
    return dict(dcs_root=dcs_root, saved_games=saved, terrains=TERRAINS, maps=len(list_maps()), db=DB,
                dcs_ok=bool(TERRAINS), db_ok=bool(DB),
                dcs_error=('Not a DCS folder (no Mods\\terrains with maps found there).' if dcs_root and not terrains_from(dcs_root) else ''),
                saved_error=('No user_data.db found there (looked in the folder and in DCS.C130J\\).' if saved and not db_from(saved) else ''),
                dcs_candidates=cands, saved_candidates=saved_candidates())


# ===================== map scanning =====================
SKIP = {'ILS_GLIDESLOPE', 'PRMG_GLIDESLOPE'}
BLK = re.compile(r"\{\s*display_name = _\('([^']*)'\);\s*beaconId = '([^']*)';.*?type = BEACON_TYPE_(\w+);\s*callsign = '([^']*)';\s*frequency = ([\d.]+);.*?latitude = ([-\d.]+), longitude = ([-\d.]+)", re.S)


def list_maps():
    if not TERRAINS: return []
    return sorted(d for d in os.listdir(TERRAINS)
                  if '._old' not in d and os.path.isfile(os.path.join(TERRAINS, d, 'beacons.lua')))


def scan_map(m):
    if m in _cache: return _cache[m]
    base = os.path.join(TERRAINS, m)
    names = {}
    try:
        r = open(os.path.join(base, 'radio.lua'), encoding='utf-8', errors='ignore').read()
        for rid, nm_ in re.findall(r"radioId = '(airfield\d+)_\d+';.*?callsign = \{\{\[\"common\"\] = \{_\(\"([^\"]*)\"\)", r, re.S):
            names.setdefault(rid, nm_.replace('_', ' '))
    except OSError:
        pass
    s = open(os.path.join(base, 'beacons.lua'), encoding='utf-8', errors='ignore').read()
    navs = []; af = {}
    for dn, bid, ty, cs, fr, la, lo in BLK.findall(s):
        la, lo = float(la), float(lo); mm = re.match(r'(airfield\d+)_', bid)
        if mm: af.setdefault(mm.group(1), []).append((la, lo))
        if ty in SKIP: continue
        navs.append(dict(name=(dn or (names.get(mm.group(1), '') if mm else '') or cs).title(),
                         type=ty.replace('_', ' '), id=cs, freq=round(float(fr) / 1e6, 3), lat=la, lon=lo))
    apts = [dict(name=names.get(k, k), type='AIRPORT', id='', freq=0,
                 lat=sum(p[0] for p in v) / len(v), lon=sum(p[1] for p in v) / len(v)) for k, v in af.items()]
    _cache[m] = dict(map=m, navaids=navs, airports=sorted(apts, key=lambda a: a['name']))
    return _cache[m]


def nm(a, b, c, d):
    t = math.radians
    h = math.sin(t(c - a) / 2) ** 2 + math.cos(t(a)) * math.cos(t(c)) * math.sin(t(d - b) / 2) ** 2
    return 2 * 3440.065 * math.asin(math.sqrt(h))


def detect_map(wps):
    """Installed map whose airports/navaids lie within 5 nm of the route's first or last waypoint."""
    best = None
    for m in list_maps():
        d = scan_map(m); pts = [(p['lat'], p['lon']) for p in d['airports'] + d['navaids']]
        for w in (wps[0], wps[-1]):
            k = min((nm(w['lat'], w['lon'], a, b) for a, b in pts), default=999)
            if k < 5 and (best is None or k < best[0]): best = (k, m)
    return best[1] if best else None



# ===================== terrain elevation (online, OpenTopoData) =====================
_elev = {}          # (lat,lon rounded) -> metres
_last_call = [0.0]


def _fetch(dataset, pts):
    url = 'https://api.opentopodata.org/v1/%s?locations=%s' % (dataset, '|'.join('%.5f,%.5f' % p for p in pts))
    wait = 1.1 - (time.time() - _last_call[0])      # the free service allows 1 request per second
    if wait > 0: time.sleep(wait)
    _last_call[0] = time.time()
    req = urllib.request.Request(url, headers={'User-Agent': 'dcs-c130j-route-editor'})
    with urllib.request.urlopen(req, timeout=25) as r:
        res = json.load(r)['results']
    return [x['elevation'] for x in res]


def elevations(points):
    """Ground elevation in metres for [(lat, lon), ...]. SRTM 30 m, ASTER 30 m where SRTM has no data."""
    keys = [(round(a, 4), round(b, 4)) for a, b in points]
    need = [k for k in dict.fromkeys(keys) if k not in _elev]
    for i in range(0, len(need), 100):
        chunk = need[i:i + 100]
        vals = _fetch('srtm30m', chunk)
        miss = [j for j, v in enumerate(vals) if v is None]
        if miss:
            for j, v in zip(miss, _fetch('aster30m', [chunk[j] for j in miss])): vals[j] = v
        for k, v in zip(chunk, vals): _elev[k] = v
    return [_elev[k] for k in keys]


def dcs_running():
    try: return b'DCS.exe' in subprocess.run(['tasklist'], capture_output=True).stdout
    except Exception: return False


# ===================== HTTP =====================
class H(BaseHTTPRequestHandler):
    def _j(self, obj, code=200):
        b = json.dumps(obj).encode(); self.send_response(code)
        self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(b)))
        self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        p = self.path
        if p == '/api/config': return self._j(apply_config(CFG.get('dcs_root', ''), CFG.get('saved_games', '')))
        if p == '/api/routes':
            if not DB: return self._j(dict(error='No user_data.db found. Set the Saved Games folder in Settings.', routes=[]))
            try:
                c = sqlite3.connect('file:' + DB.replace('\\', '/') + '?mode=ro', uri=True)
                rows = c.execute('select name,main_pts,origin,dest,alt,rwy_dep,rwy_arr from routes').fetchall(); c.close()
            except sqlite3.Error as e:
                return self._j(dict(error='Cannot read the database: %s' % e, routes=[]))
            rs = [dict(name=n, origin=o, dest=d, alt=a, rwy_dep=rd, rwy_arr=ra, wps=parse(pt)) for n, pt, o, d, a, rd, ra in rows]
            for r in rs: r['map'] = detect_map(r['wps']) if r['wps'] else None
            return self._j(dict(dcs_running=dcs_running(), routes=rs))
        if p == '/api/holds':
            try: return self._j(dict(holds=json.load(open(HOLDS_FILE, encoding='utf-8'))))
            except (OSError, ValueError): return self._j(dict(holds={}))
        if p == '/api/threats':
            try: return self._j(dict(threats=json.load(open(THREATS_FILE, encoding='utf-8'))))
            except (OSError, ValueError): return self._j(dict(threats=[]))
        if p == '/api/maps': return self._j(dict(terrains=TERRAINS, maps=list_maps()))
        if p.startswith('/api/navaids?map='):
            m = p.split('=', 1)[1]
            if m not in list_maps(): return self._j(dict(error='Map not installed'), 404)
            return self._j(scan_map(m))
        if p.split('?')[0] in ('/', '/index.html'):
            b = open(os.path.join(HERE, 'index.html'), 'rb').read(); self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8'); self.send_header('Content-Length', str(len(b)))
            self.end_headers(); self.wfile.write(b); return
        self.send_error(404)

    def do_POST(self):
        d = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path == '/api/holds':
            ok = {str(n): dict(fix=str(v['fix']), course=float(v['course']) % 360, turn='R' if v.get('turn') == 'R' else 'L',
                               leg=float(v['leg']), width=float(v['width']))
                  for n, v in d.get('holds', {}).items() if float(v['leg']) > 0 and float(v['width']) > 0}
            json.dump(ok, open(HOLDS_FILE, 'w', encoding='utf-8'), indent=1)
            return self._j(dict(ok=True, count=len(ok)))
        if self.path == '/api/threats':
            ok = [dict(name=str(t['name'])[:10], lat=float(t['lat']), lon=float(t['lon']), r=float(t['r']), cleared=bool(t.get('cleared')))
                  for t in d.get('threats', []) if float(t['r']) >= 0]
            json.dump(ok, open(THREATS_FILE, 'w', encoding='utf-8'), indent=1)
            return self._j(dict(ok=True, count=len(ok)))
        if self.path == '/api/config':
            st = apply_config(d.get('dcs_root', '').strip(), d.get('saved_games', '').strip())
            if not st['dcs_error'] and not st['saved_error']:
                CFG.update(dcs_root=st['dcs_root'], saved_games=st['saved_games'])
                json.dump(dict(dcs_root=st['dcs_root'], saved_games=st['saved_games']), open(CFG_FILE, 'w', encoding='utf-8'), indent=1)
            return self._j(st)
        if self.path == '/api/elevation':
            pts = [(float(p[0]), float(p[1])) for p in d.get('points', [])][:2000]
            try: return self._j(dict(elev=elevations(pts)))
            except Exception as e: return self._j(dict(error='Elevation service unavailable: %s' % e), 502)
        if not DB: return self._j(dict(error='No user_data.db found.'), 400)
        if dcs_running(): return self._j(dict(error='DCS is running. Close it first.'), 409)
        bk = DB + '.bak-' + time.strftime('%Y%m%d-%H%M%S'); shutil.copy2(DB, bk)
        c = sqlite3.connect(DB)
        if self.path == '/api/delete':
            c.execute('delete from routes where name=?', (d['name'],))
        elif self.path == '/api/copy':
            new = re.sub(r'[^A-Za-z0-9_-]', '', d['newname'])[:10]
            if not new or c.execute('select 1 from routes where name=?', (new,)).fetchone():
                c.close(); os.remove(bk); return self._j(dict(error='Name empty or already used.'), 400)
            row = list(c.execute('select * from routes where name=?', (d['name'],)).fetchone()); row[0] = new
            if d.get('clear'):   # new route: keep only origin and destination
                cols = [r[1] for r in c.execute('pragma table_info(routes)')]; i = cols.index('main_pts')
                w = re.findall(r'\(([^)]*)\)', row[i]); row[i] = '(' + w[0] + '),(' + w[-1] + ')'
            c.execute('insert into routes values (%s)' % ','.join('?' * len(row)), row)
        else:
            c.execute('update routes set main_pts=? where name=?', (build(d['wps']), d['name']))
        c.commit(); c.close()
        self._j(dict(ok=True, backup=os.path.basename(bk)))

    def log_message(self, *a): pass


CFG = load_cfg()
apply_config(CFG.get('dcs_root', ''), CFG.get('saved_games', ''))

if __name__ == '__main__':
    print('C-130J route editor: http://127.0.0.1:%d' % PORT)
    print('  database :', DB or 'NOT FOUND (set it in Settings)')
    print('  terrains :', TERRAINS or 'NOT FOUND (set it in Settings)')
    webbrowser.open('http://127.0.0.1:%d' % PORT)
    ThreadingHTTPServer(('127.0.0.1', PORT), H).serve_forever()
