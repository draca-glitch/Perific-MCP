"""Client (stdlib only) for the Perific portal (formerly Enegic), the web service a Perific power
meter reports to and from which it limits the current of EV chargers: what the meter measures,
what the load balancer is set to, and what it last told the chargers.

Library:  Perific(load_config()).status()
CLI:      perific status | overview | meter | history | balancer | sent | alarms | schedule | peaks | whoami

Config: ~/.config/perific-mcp/secrets.env (PERIFIC_USER, PERIFIC_PASSWORD) and settings.env
(PERIFIC_API, PERIFIC_CACHE); PERIFIC_SECRETS / PERIFIC_SETTINGS name other files, and a PERIFIC_*
variable in the environment wins over both.

This module only reads. The portal's API reads with GET, PUT and POST alike, so the method of a
request says nothing about what it does: the only requests this client can make are the login and
the ones in READS.
"""
import argparse
import datetime
import http.client
import json
import os
import sys
import unicodedata
import urllib.parse
import zoneinfo

from . import __version__

DEFAULT_API = 'https://api.perific.com'
CONFIG_DIR = os.path.join('~', '.config', 'perific-mcp')
USER_AGENT = f'perific-mcp/{__version__}'
TIMEOUT = 30
MAX_BODY = 8 * 1024 * 1024
LOCAL_HOSTS = ('127.0.0.1', 'localhost', '::1')
LOGIN = 'v2/auth/login'

# Everything this client may ask, besides the login: name -> (method, path). All of them read.
READS = {
    'overview': ('GET', 'getaccountoverview'),
    'reporters': ('GET', 'getreporterssettingsforuser'),
    'sent': ('GET', 'getlatestsentreporterpacketsforuser'),
    'licenses': ('GET', 'getuserlicenses'),
    'peaks': ('GET', 'shield/state'),
    'packets': ('PUT', 'getlatestpackets'),
    'alarms': ('PUT', 'getalarms'),
    'phase': ('PUT', 'getphasedata'),
    'schedule': ('PUT', 'getreporterschemas'),
}

# resolution -> (the portal's name, its GroupBy, the longest period in hours this client asks for)
RESOLUTIONS = {'minute': ('Minute', 'Day', 6), 'hour': ('Hour', 'Day', 31 * 24), 'day': ('Day', 'Month', 366 * 24)}

# The codes of a meter packet, as far as they are understood (docs/protocol.md says from what).
VALUES = {
    'hiavg': 'current_avg_a', 'himin': 'current_min_a', 'himax': 'current_max_a', 'huavg': 'voltage_avg_v',
    'hwpi': 'energy_in_kwh_per_phase', 'hwpo': 'energy_out_kwh_per_phase',
    'hwi': 'meter_in_kwh', 'hwo': 'meter_out_kwh',
    # Other generations of the meter: the same without the leading h, and the optical reader on a
    # meter's LED (energy counter in watt-seconds, lowest and highest of the period; power in W).
    'iavg': 'current_avg_a', 'uavg': 'voltage_avg_v',
    'eyeemin': 'optical_counter_ws_min', 'eyeemax': 'optical_counter_ws_max', 'eyepavg': 'optical_power_w',
}
PACKETS = {'PhaseRealTime': 'now', 'PhaseMinute': 'last_minute', 'PhaseHour': 'last_hour', 'PhaseDay': 'last_day'}


class PerificError(Exception):
    """Something the caller can be told as it is: a refused login, an unknown meter, a portal that
    does not answer."""


# ---------------------------------------------------------------- configuration
def _read_env(path):
    out = {}
    try:
        with open(os.path.expanduser(path), encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    key, _, value = line.partition('=')
                    out[key.strip()] = value.strip().strip('"\'')
    except FileNotFoundError:
        pass
    return out


def load_config(environ=None):
    environ = os.environ if environ is None else environ
    cfg = {}
    cfg.update(_read_env(environ.get('PERIFIC_SETTINGS') or os.path.join(CONFIG_DIR, 'settings.env')))
    cfg.update(_read_env(environ.get('PERIFIC_SECRETS') or os.path.join(CONFIG_DIR, 'secrets.env')))
    cfg.update({k: v for k, v in environ.items() if k.startswith('PERIFIC_')})
    return cfg


def scrub(text, cfg):
    """The text without the password, should an error ever carry it."""
    password = (cfg or {}).get('PERIFIC_PASSWORD')
    return text.replace(password, '***') if password and len(password) >= 4 else text


def fold(text):
    text = unicodedata.normalize('NFKD', str(text or '')).casefold()
    return ''.join(c for c in text if not unicodedata.combining(c))


# ---------------------------------------------------------------- time
def _zone(name):
    try:
        return zoneinfo.ZoneInfo(name or 'UTC')
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        return datetime.timezone.utc


def _stamp(ms, zone):
    """An epoch in milliseconds as the two times a reader wants: UTC and the meter's own."""
    try:
        t = datetime.datetime.fromtimestamp(ms / 1000, datetime.timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return {}
    return {'at_utc': t.strftime('%Y-%m-%dT%H:%M:%SZ'), 'at_local': t.astimezone(zone).strftime('%Y-%m-%d %H:%M:%S'),
            'age_seconds': max(0, round((datetime.datetime.now(datetime.timezone.utc) - t).total_seconds()))}


def _moment(text, zone, what):
    """A day (2026-12-12) or a minute (2026-12-12T19:00, 2026-12-12 19:00) in the meter's time."""
    text = str(text).strip().replace(' ', 'T')
    for form in ('%Y-%m-%d', '%Y-%m-%dT%H:%M', '%Y-%m-%dT%H:%M:%S'):
        try:
            return datetime.datetime.strptime(text, form).replace(tzinfo=zone)
        except ValueError:
            pass
    raise PerificError(f'{what} must be a day (2026-12-12) or a time (2026-12-12T19:00), not {text[:30]!r}')


def _offset(t):
    s = t.strftime('%Y-%m-%dT%H:%M:%S%z')
    return s[:-2] + ':' + s[-2:]


def _values(data):
    out, other = {}, {}
    for key, value in (data or {}).items():
        if key in VALUES:
            out.setdefault(VALUES[key], value) if key in ('iavg', 'uavg') else out.__setitem__(VALUES[key], value)
        elif key != 'dv':
            other[key] = value
    amps, volts = out.get('current_avg_a'), out.get('voltage_avg_v')
    if _numbers(amps) and _numbers(volts) and len(amps) == len(volts):
        # current times voltage: apparent power, a little above what a meter with power factor would bill
        phases = [round(a * v / 1000, 3) for a, v in zip(amps, volts)]
        out['power_kva_per_phase'], out['power_kva_total'] = phases, round(sum(phases), 3)
    if other:
        out['other'] = other
    return out


def _numbers(values):
    return isinstance(values, list) and values and all(type(v) in (int, float) for v in values)


# ---------------------------------------------------------------- the portal
class Perific:
    def __init__(self, cfg=None):
        self.cfg = load_config() if cfg is None else cfg
        self.api = (self.cfg.get('PERIFIC_API') or DEFAULT_API).rstrip('/')
        url = urllib.parse.urlsplit(self.api)
        if url.scheme != 'https' and not (url.scheme == 'http' and url.hostname in LOCAL_HOSTS):
            raise PerificError('PERIFIC_API must be an https address')
        self._url = url
        self._token = None
        self._valid_to = None
        self.user = None

    # ------------------------------------------------------------ transport
    def _http(self, method, path, body=None, token=None):
        kind = http.client.HTTPSConnection if self._url.scheme == 'https' else http.client.HTTPConnection
        conn = kind(self._url.hostname, self._url.port, timeout=TIMEOUT)
        headers = {'Accept': 'application/json', 'User-Agent': USER_AGENT}
        raw = None
        if body is not None:
            raw = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        if token:                                   # the newer paths and the older ones take it differently
            headers.update({'Authorization': f'Bearer {token}'} if path.startswith('v2/') else {'X-Authorization': token})
        try:
            conn.request(method, f'{self._url.path}/{path}', body=raw, headers=headers)
            res = conn.getresponse()
            data = res.read(MAX_BODY + 1)
        except (OSError, http.client.HTTPException) as e:
            raise PerificError(f'the portal did not answer ({type(e).__name__}: {e})') from None
        finally:
            conn.close()
        if len(data) > MAX_BODY:
            raise PerificError('the portal sent more than this client reads')
        return res.status, data.decode('utf-8', 'replace')

    @staticmethod
    def _json(text, what):
        try:
            return json.loads(text)
        except ValueError:
            raise PerificError(f'{what}: the portal answered something that is not JSON') from None

    def login(self):
        user, password = self.cfg.get('PERIFIC_USER'), self.cfg.get('PERIFIC_PASSWORD')
        if not user or not password:
            raise PerificError('no login: PERIFIC_USER and PERIFIC_PASSWORD are not set (see secrets.env.example)')
        status, text = self._http('POST', LOGIN, {'username': user, 'password': password})
        if status != 200:
            raise PerificError(f'the login was refused ({status})')
        out = self._json(text, 'login')
        info = out.get('tokenInfo') if isinstance(out, dict) else None
        if not isinstance(info, dict) or not isinstance(info.get('token'), str) or not info['token']:
            raise PerificError('the login was answered without a token')
        self._token = info['token']
        try:
            self._valid_to = datetime.datetime.strptime(info.get('validTo', ''), '%Y-%m-%dT%H:%M:%SZ').replace(
                tzinfo=datetime.timezone.utc)
        except ValueError:
            self._valid_to = None
        self.user = out.get('user') if isinstance(out.get('user'), dict) else {}
        return self.user

    def _fresh(self):
        if not self._token:
            return False
        if self._valid_to is None:
            return True
        return datetime.datetime.now(datetime.timezone.utc) < self._valid_to - datetime.timedelta(seconds=60)

    def read(self, name, body=None):
        """One of READS, logged in. A 401 gets one new login; a second 401 is the answer."""
        method, path = READS[name]
        renewed = False
        if not self._fresh():
            self.login()
            renewed = True
        status, text = self._http(method, path, body, self._token)
        if status == 401 and not renewed:
            self.login()
            status, text = self._http(method, path, body, self._token)
        if status == 204 or (status == 200 and not text.strip()):
            return None
        if status == 401:
            raise PerificError(f'{path}: refused (401) with a new login; the portal answers like this for a meter or '
                               'rule that does not belong to the account')
        if status != 200:
            message = ''
            try:
                message = (json.loads(text) or {}).get('ErrorMessage') or ''
            except (ValueError, AttributeError):
                pass
            raise PerificError(f'{path}: the portal answered {status}' + (f' ({message})' if message else ''))
        return self._json(text, path)

    # ------------------------------------------------------------ what is on the account
    def overview(self):
        """The account as the portal lists it: meters, load balancer rules, chargers, anything else."""
        raw = self.read('overview') or {}
        user = raw.get('User') or {}
        out = {'account': {'user_id': user.get('UserId'), 'username': user.get('Username'), 'domain': user.get('Domain'),
                           'created': user.get('CreationTime')},
               'meters': [], 'balancers': [], 'chargers': [], 'other': []}
        for item in raw.get('Items') or []:
            if not isinstance(item, dict) or item.get('DeletionTime'):
                continue
            base = {'id': item.get('ItemId'), 'name': item.get('Name'), 'type': item.get('ItemSubType'),
                    'state': item.get('ItemState'), 'created': item.get('CreationTime')}
            settings = item.get('UserSettings') or {}
            kind = item.get('ItemType')
            if kind == 'Phase':
                phase = settings.get('phase') or {}
                base.update({'timezone': item.get('TimeZone'), 'mac': item.get('MacAddress'),
                             'location': phase.get('locationinfo'), 'voltage': phase.get('voltage'),
                             'nodes': [{'name': n.get('name'), 'type': n.get('type'), 'fuse_a': n.get('fuselevel'),
                                        'phases': sum(1 for p in n.get('phases') or [] if p.get('active'))}
                                       for n in phase.get('nodelist') or [] if isinstance(n, dict)]})
                out['meters'].append(base)
            elif kind == 'Reporter':
                out['balancers'].append(base)
            elif kind == 'Charger':
                base.update({'charger_id': settings.get('ChargerId'), 'balancer_id': _int(settings.get('ReporterId')),
                             'installation_id': settings.get('InstallationId')})
                out['chargers'].append(base)
            else:
                out['other'].append(base)
        return out

    def meter(self, name=None, overview=None):
        """The meter a name or id points at; the only one when nothing is named."""
        meters = (overview or self.overview())['meters']
        if not meters:
            raise PerificError('the account has no meter')
        if name is None or str(name).strip() == '':
            if len(meters) == 1:
                return meters[0]
            raise PerificError('several meters, name one: ' + ', '.join(f'{m["name"]} ({m["id"]})' for m in meters))
        want = fold(name).strip()
        hits = [m for m in meters if str(m['id']) == want] or [m for m in meters if want in fold(m['name'])]
        if len(hits) == 1:
            return hits[0]
        raise PerificError((f'no meter matches {name!r}' if not hits else f'{name!r} matches several meters')
                           + '; there are: ' + ', '.join(f'{m["name"]} ({m["id"]})' for m in meters))

    # ------------------------------------------------------------ the meter
    def live(self, name=None, overview=None):
        """What the meter last reported: now, and its sums of the last minute, hour and day."""
        meter = self.meter(name, overview)
        zone = _zone(meter.get('timezone'))
        packets = self.read('packets', {'IncludeSharedItems': True}) or []
        mine = next((p.get('LatestPackets') or {} for p in packets
                     if isinstance(p, dict) and p.get('ItemId') == meter['id']), {})
        out = {'meter': {k: meter.get(k) for k in ('id', 'name', 'location', 'timezone')}}
        for key, label in PACKETS.items():
            packet = mine.get(key)
            if isinstance(packet, dict) and packet:
                out[label] = {**_stamp(packet.get('ts'), zone), **_values(packet.get('data'))}
                out['meter'].update({'firmware': packet.get('fw'), 'wifi_rssi': packet.get('rssi')})
        if 'now' not in out:
            out['note'] = 'the portal has no current reading of this meter'
        return out

    def history(self, name=None, start=None, end=None, resolution='hour', overview=None):
        """The meter's readings over a period, one row per minute, hour or day. start and end are a
        day or a time in the meter's own time; end is not included. Without start: today so far."""
        if resolution not in RESOLUTIONS:
            raise PerificError(f'resolution must be one of {", ".join(RESOLUTIONS)}')
        portal_name, group, longest = RESOLUTIONS[resolution]
        meter = self.meter(name, overview)
        zone = _zone(meter.get('timezone'))
        now = datetime.datetime.now(zone)
        if start is None:
            if end is not None:
                raise PerificError('end without start')
            begin = now.replace(hour=0, minute=0, second=0, microsecond=0)
            if resolution == 'minute':
                begin = (now - datetime.timedelta(hours=1)).replace(second=0, microsecond=0)
            if resolution == 'day':
                begin = begin - datetime.timedelta(days=30)
        else:
            begin = _moment(start, zone, 'start')
        if end is None:
            if resolution == 'minute':
                stop = (now + datetime.timedelta(minutes=1)).replace(second=0, microsecond=0) if start is None else \
                    begin + datetime.timedelta(hours=1)
            elif resolution == 'hour' and start is not None and len(str(start).strip()) == 10:
                stop = begin + datetime.timedelta(days=1)             # a day named alone: that day
            else:
                stop = (now + datetime.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        else:
            stop = _moment(end, zone, 'end')
        if stop <= begin:
            raise PerificError('end must be after start')
        if (stop - begin).total_seconds() > longest * 3600:
            limit = f'{longest // 24} days' if longest >= 48 else f'{longest} hours'
            raise PerificError(f'{resolution} readings are given for at most {limit} at a time')
        raw = self.read('phase', {'ItemId': meter['id'], 'StartTime': _offset(begin), 'EndTime': _offset(stop),
                                  'Resolution': portal_name, 'GroupBy': group, 'TimeZone': meter.get('timezone') or 'UTC'})
        rows = []
        for group_row in raw or []:
            for row in (group_row or {}).get('data') or []:
                if isinstance(row, dict):
                    rows.append({'time': str(row.get('ts', '')).replace('T', ' '), **_values(row.get('data'))})
        rows.sort(key=lambda r: r['time'])
        return {'meter': {k: meter.get(k) for k in ('id', 'name', 'timezone')}, 'resolution': resolution,
                'from': begin.strftime('%Y-%m-%d %H:%M'), 'until': stop.strftime('%Y-%m-%d %H:%M'),
                'rows': rows, 'count': len(rows)}

    # ------------------------------------------------------------ the load balancer
    def balancers(self, overview=None):
        """Every load balancer rule: which chargers it governs and how it is set."""
        overview = overview or self.overview()
        raw = self.read('reporters') or {}
        names = {b['id']: b['name'] for b in overview['balancers']}
        meters = {m['id']: m['name'] for m in overview['meters']}
        out = []
        for key, rules in raw.items():
            if not key.endswith('Reporters') or not isinstance(rules, list):
                continue
            for rule in rules:
                if not isinstance(rule, dict) or rule.get('DeletionTime'):
                    continue
                simple = rule.get('SimpleSettings') or {}
                user = rule.get('UserSettings') or {}
                tariff = user.get('PowerTariff') or {}
                solar = user.get('SolarSettings') or {}
                rid = rule.get('ReporterId')
                override = simple.get('PhaseCurrentOverride')
                out.append({
                    'id': rid, 'name': names.get(rid), 'chargers_of': key[:-len('Reporters')],
                    'installation_id': rule.get('InstallationId'),
                    'meter': {'id': simple.get('ItemId'), 'name': meters.get(simple.get('ItemId'))},
                    'mains_fuse_a': simple.get('MainsFuseLevel'), 'charger_fuse_a': simple.get('ChargerFuseLevel'),
                    'safe_mode_current_a': simple.get('SafeModeCurrent'), 'delay_resume': simple.get('DelayResume'),
                    'allowed_current': simple.get('AllowedCurrent'),
                    'phase_current_override': None if override in (None, [-1, -1, -1]) else override,
                    'algorithm': rule.get('AlgorithmType'), 'data': rule.get('DataType'),
                    'mode': user.get('Mode'), 'previous_mode': user.get('PreviousMode'),
                    'sending_stopped': bool(user.get('DoNotSend')), 'uses_schedule': bool(simple.get('UseSchema')),
                    'test': bool(simple.get('Test')),
                    'power_tariff': {'enabled': bool(tariff.get('Enabled')), 'from': tariff.get('Start'),
                                     'until': tariff.get('End'), 'virtual_fuse_a': tariff.get('VirtualFuse'),
                                     'days': tariff.get('EnabledDays')},
                    'solar': {'enabled': bool(solar.get('Enabled'))},
                    'chargers': sorted(c['name'] or '' for c in overview['chargers'] if c.get('balancer_id') == rid),
                    'created': rule.get('CreationTime')})
        return out

    def sent(self):
        """What each load balancer rule last told the chargers' cloud, and why."""
        raw = self.read('sent') or {}
        out = []
        for key, packets in raw.items():
            if not key.endswith('PacketsList') or not isinstance(packets, list):
                continue
            for packet in packets:
                if not isinstance(packet, dict):
                    continue
                data, info = packet.get('Data') or {}, packet.get('Info') or {}
                row = {'balancer_id': packet.get('ReporterId'), 'to': key[:-len('PacketsList')],
                       'what': packet.get('Function'), 'status': packet.get('StatusCode'),
                       'calculated_at': packet.get('TimeStamp'), 'last_sent_at': info.get('ActualSent'),
                       'available_current_a': [data.get(f'AvailableCurrentPhase{n}') for n in (1, 2, 3)]
                       if 'AvailableCurrentPhase1' in data else None,
                       'because': sorted(k for k, v in info.items() if v is True)}
                if row['available_current_a'] is None:
                    row['data'] = data
                if packet.get('Debug'):
                    row['debug'] = packet['Debug']
                out.append(row)
        return out

    def alarms(self):
        raw = self.read('alarms') or {}
        return {'settings': raw.get('AlarmSettings'), 'offline': raw.get('OfflineAlarms') or [],
                'temperature_humidity': raw.get('TempHumidityAlarms') or [], 'plug': raw.get('PlugAlarms') or []}

    def schedule(self, balancer_id):
        """The schedule of a load balancer rule; None when it has none."""
        return self.read('schedule', {'ItemId': balancer_id})

    def peaks(self):
        """The power peaks the portal keeps for the power tariff, as it gives them."""
        return self.read('peaks')

    def whoami(self):
        raw = self.read('licenses') or {}
        if self.user is None:
            self.login()
        user = self.user or {}
        return {'user_id': user.get('id'), 'username': user.get('username'), 'domain': user.get('domain'),
                'two_factor': user.get('mfaEnabled'), 'session_valid_to_utc':
                    self._valid_to.strftime('%Y-%m-%dT%H:%M:%SZ') if self._valid_to else None,
                'licenses': [{'name': lic.get('Name'), 'activated': lic.get('ActivationDate'),
                              'expires': lic.get('ExpirationDate')} for lic in raw.get('Licenses') or []
                             if isinstance(lic, dict)]}

    def status(self, name=None):
        """The one answer to "what is the load balancer doing": the reading, the rule, the last word."""
        overview = self.overview()
        live = self.live(name, overview)
        rules = [b for b in self.balancers(overview) if b['meter']['id'] == live['meter']['id']]
        sent = {s['balancer_id']: s for s in self.sent()}
        out = {'meter': live['meter'], 'now': live.get('now'), 'balancers': []}
        if 'note' in live:
            out['note'] = live['note']
        for rule in rules:
            last = sent.get(rule['id'])
            out['balancers'].append({
                'name': rule['name'], 'id': rule['id'], 'mode': rule['mode'], 'sending_stopped': rule['sending_stopped'],
                'mains_fuse_a': rule['mains_fuse_a'], 'charger_fuse_a': rule['charger_fuse_a'],
                'power_tariff': rule['power_tariff'], 'chargers': len(rule['chargers']),
                'last_told_chargers': None if last is None else
                {k: last[k] for k in ('available_current_a', 'because', 'status', 'calculated_at', 'last_sent_at')}})
        return out


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


# ---------------------------------------------------------------- command line
def main(argv=None):
    parser = argparse.ArgumentParser(prog='perific', description=__doc__.split('\n\n')[0])
    parser.add_argument('--version', action='version', version=__version__)
    sub = parser.add_subparsers(dest='cmd', required=True)
    for name in ('status', 'meter'):
        sub.add_parser(name).add_argument('meter', nargs='?')
    for name in ('overview', 'balancer', 'sent', 'alarms', 'peaks', 'whoami'):
        sub.add_parser(name)
    hist = sub.add_parser('history')
    hist.add_argument('meter', nargs='?')
    hist.add_argument('--start')
    hist.add_argument('--end')
    hist.add_argument('--resolution', default='hour', choices=list(RESOLUTIONS))
    sub.add_parser('schedule').add_argument('balancer', type=int)
    args = parser.parse_args(argv)
    cfg = load_config()
    try:
        p = Perific(cfg)
        out = {'status': lambda: p.status(args.meter), 'meter': lambda: p.live(args.meter), 'overview': p.overview,
               'balancer': p.balancers, 'sent': p.sent, 'alarms': p.alarms, 'peaks': p.peaks, 'whoami': p.whoami,
               'history': lambda: p.history(args.meter, args.start, args.end, args.resolution),
               'schedule': lambda: p.schedule(args.balancer)}[args.cmd]()
    except PerificError as e:
        print(scrub(f'perific: {e}', cfg), file=sys.stderr)
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
