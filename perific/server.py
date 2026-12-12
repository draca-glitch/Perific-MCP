"""MCP server (stdio, JSON-RPC, stdlib only) for the Perific portal (formerly Enegic): the power
meter of a property and the load balancer that limits its EV chargers from it. What the meter
measures, how the balancer is set, and what it last told the chargers and why.

Run:  perific-mcp      (or python3 -m perific.server)
Config: see client.py and settings.env.example.

Everything here reads. The login is kept between tool calls, and an answer of the portal is reused
for PERIFIC_CACHE seconds (30), so several questions in a row ask the portal once.
"""
import json
import math
import sys
import time
import traceback

from . import __version__
from .client import RESOLUTIONS, Perific, PerificError, load_config, scrub

SERVER_INFO = {'name': 'perific', 'version': __version__}
INSTRUCTIONS = (
    'Perific (formerly Enegic): the power meter of a property and the load balancer that limits its EV chargers '
    'from what the meter measures. Everything here reads; nothing can be changed from here. '
    'perific_status answers "what is the load balancer doing right now": the current on each phase, the rule that '
    'governs the chargers, and what it last told them (the current they may draw together, per phase) and because of '
    'what: VirtualFuse means the power tariff limit is what holds them back, Offline that the meter is not '
    'reporting, ScheduleBlocking that a schedule stops charging. perific_history gives the readings over a period, '
    'perific_balancer every setting of the rules, perific_overview what is on the account. '
    'A meter is named by its name or id; with one meter it may be left out. Times are the meter\'s own time zone '
    'unless a field says utc. Currents are amperes per phase [L1, L2, L3], voltages are volts, energy is kWh. '
    'The balancer only sets what the chargers may draw; what each charger did with it is in the chargers\' own '
    'system. Names, addresses and e-mail addresses are the account\'s own: keep them as they are.')
DEFAULT_CACHE = 30.0

_client = None
_cache = {}                    # key -> (monotonic time, answer)


def client():
    global _client
    if _client is None:
        _client = Perific(load_config())
    return _client


def reset():
    global _client
    _client = None
    _cache.clear()


def _cache_seconds():
    try:
        seconds = float(client().cfg.get('PERIFIC_CACHE', DEFAULT_CACHE))
    except ValueError:
        return DEFAULT_CACHE
    return seconds if math.isfinite(seconds) and seconds >= 0 else DEFAULT_CACHE


def cached(key, make, refresh=False):
    hit = _cache.get(key)
    if hit and not refresh and time.monotonic() - hit[0] < _cache_seconds():
        return hit[1]
    out = make()
    _cache[key] = (time.monotonic(), out)
    return out


def _overview(a):
    return cached('overview', client().overview, a.get('refresh', False))


# ---------------------------------------------------------------- tools
def t_status(a):
    return cached(('status', a.get('meter')), lambda: client().status(a.get('meter')), a.get('refresh', False))


def t_overview(a):
    return _overview(a)


def t_meter(a):
    return cached(('live', a.get('meter')), lambda: client().live(a.get('meter'), _overview(a)), a.get('refresh', False))


def t_history(a):
    resolution = a.get('resolution', 'hour')
    out = client().history(a.get('meter'), a.get('start'), a.get('end'), resolution, _overview(a))
    limit = a.get('limit', 200)
    if limit < 1:
        raise PerificError('limit must be at least 1')
    if out['count'] > limit:
        out['rows'] = out['rows'][-limit:]
        out['note'] = f'the last {limit} of {out["count"]} rows; ask for a shorter period or a higher limit for the rest'
    return out


def t_balancer(a):
    return cached('balancers', lambda: client().balancers(_overview(a)), a.get('refresh', False))


def t_sent(a):
    return cached('sent', client().sent, a.get('refresh', False))


def t_alarms(a):
    return cached('alarms', client().alarms, a.get('refresh', False))


def t_schedule(a):
    rules = t_balancer(a)
    if not rules:
        raise PerificError('the account has no load balancer rule')
    want = a.get('balancer')
    if want is None:
        if len(rules) > 1:
            raise PerificError('several rules, give the id of one: ' + ', '.join(f'{r["name"]} ({r["id"]})' for r in rules))
        rule = rules[0]
    else:
        rule = next((r for r in rules if r['id'] == want), None)
        if rule is None:
            raise PerificError(f'no rule {want}; there are: ' + ', '.join(f'{r["name"]} ({r["id"]})' for r in rules))
    schedule = client().schedule(rule['id'])
    return {'balancer': {'id': rule['id'], 'name': rule['name']}, 'uses_schedule': rule['uses_schedule'],
            'schedule': schedule, **({'note': 'no schedule is stored for this rule'} if schedule is None else {})}


def t_peaks(a):
    return cached('peaks', lambda: {'peaks': client().peaks()}, a.get('refresh', False))


def t_whoami(a):
    return cached('whoami', client().whoami, a.get('refresh', False))


METER = {'type': 'string', 'description': 'The meter, by name (a part is enough) or id. May be left out when the account has one.'}
REFRESH = {'type': 'boolean', 'description': 'true asks the portal again instead of reusing an answer up to half a minute old.'}
TOOLS = [
    ('perific_status', 'What the load balancer is doing right now, in one answer: the current on each phase as the meter '
     'last reported it (with its age), the rule that governs the chargers (mode, fuses, power tariff with its virtual fuse) '
     'and what the rule last told the chargers: the current they may draw together per phase, and because of what '
     '(VirtualFuse, Offline, ScheduleBlocking, Solar). Start here for "why is charging slow".',
     {'meter': METER, 'refresh': REFRESH}, [], t_status),
    ('perific_overview', 'What is on the account: the meters with their location and fuse, the load balancer rules, the chargers '
     'each rule governs (name, charger id, installation), and anything else listed.', {'refresh': REFRESH}, [], t_overview),
    ('perific_meter', 'The meter\'s latest readings: now (current and voltage per phase), and its sums for the last whole minute, '
     'hour and day (average, lowest and highest current, energy per phase, the meter\'s running total in kWh).',
     {'meter': METER, 'refresh': REFRESH}, [], t_meter),
    ('perific_history', 'The meter\'s readings over a period, one row per minute, hour or day: average, lowest and highest '
     'current per phase, voltage, energy per phase, running total. Without start: the last hour by minute, today by hour, '
     'the last 30 days by day. A start that is only a day, by hour, gives that day. end is not included. At most 6 hours '
     'by minute, 31 days by hour, 366 days by day per call.',
     {'meter': METER,
      'start': {'type': 'string', 'description': 'A day (2026-12-12) or a time (2026-12-12T19:00) in the meter\'s time zone.'},
      'end': {'type': 'string', 'description': 'A day or a time, not included.'},
      'resolution': {'type': 'string', 'enum': list(RESOLUTIONS), 'description': 'minute, hour (default) or day.'},
      'limit': {'type': 'integer', 'description': 'The most rows to give, the latest ones; default 200.'}}, [], t_history),
    ('perific_balancer', 'Every load balancer rule with all its settings: whose chargers it limits, the meter it listens to, '
     'mains fuse and charger fuse, safe mode current (what the chargers get when the meter is silent), mode, whether sending '
     'is stopped, the power tariff (hours, days, virtual fuse), solar, a current override, and the chargers under it.',
     {'refresh': REFRESH}, [], t_balancer),
    ('perific_sent', 'What each rule last told the chargers\' cloud: the available current per phase, when it was calculated, '
     'when a value was last actually sent, the status of the sending, and the reasons that shaped it.',
     {'refresh': REFRESH}, [], t_sent),
    ('perific_alarms', 'The alarms set up on the account (offline alarms and others) as the portal stores them.',
     {'refresh': REFRESH}, [], t_alarms),
    ('perific_schedule', 'The schedule of a load balancer rule, when it has one.',
     {'balancer': {'type': 'integer', 'description': 'The id of the rule, from perific_balancer. May be left out with one rule.'},
      'refresh': REFRESH}, [], t_schedule),
    ('perific_peaks', 'The power peaks the portal keeps for the power tariff, as it gives them.', {'refresh': REFRESH}, [], t_peaks),
    ('perific_whoami', 'The login in use, how long its session is valid, and the licences of the account.',
     {'refresh': REFRESH}, [], t_whoami),
]
TOOL_MAP = {t[0]: t for t in TOOLS}


# ---------------------------------------------------------------- JSON-RPC over stdio
def send(msg):
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + '\n')
    sys.stdout.flush()


def _scrub(text):
    return scrub(text, _client.cfg if _client is not None else load_config())


def handle(req):
    method, rid = req.get('method'), req.get('id')
    if method == 'initialize':
        ver = (req.get('params') or {}).get('protocolVersion') or '2025-06-18'
        return {'protocolVersion': ver, 'capabilities': {'tools': {}}, 'instructions': INSTRUCTIONS, 'serverInfo': SERVER_INFO}
    if method == 'ping':
        return {}
    if method == 'tools/list':
        return {'tools': [{'name': n, 'description': d,
                           'inputSchema': {'type': 'object', 'properties': p, 'required': r, 'additionalProperties': False},
                           'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True,
                                           'openWorldHint': True}}
                          for n, d, p, r, _ in TOOLS]}
    if method == 'tools/call':
        if rid is None:
            return None
        p = req.get('params')
        p = p if isinstance(p, dict) else {}
        name, args = p.get('name'), p.get('arguments')
        if not isinstance(name, str) or name not in TOOL_MAP:
            return _error(f'unknown tool {name}' if isinstance(name, str) or name is None else 'the tool name must be a text')
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return _error(f'the arguments of {name} must be an object')
        try:
            _check_arguments(name, args)
            out = TOOL_MAP[name][4](args)
            return {'content': [{'type': 'text', 'text': _scrub(json.dumps(out, ensure_ascii=False, indent=1))}]}
        except PerificError as e:
            return _error(f'Perific: {e}')
        except Exception as e:  # noqa: BLE001
            print(_scrub(traceback.format_exc()), file=sys.stderr)
            return _error(f'{type(e).__name__}: {e}')
    if rid is not None:
        raise LookupError(method)
    return None


def _error(text):
    return {'content': [{'type': 'text', 'text': _scrub(text)}], 'isError': True}


JSON_TYPES = {'string': lambda v: isinstance(v, str), 'boolean': lambda v: isinstance(v, bool),
              'integer': lambda v: type(v) is int, 'number': lambda v: type(v) in (int, float) and math.isfinite(v)}


def _check_arguments(name, args):
    """The arguments a tool was called with, against its schema: no names it does not take, each
    value of the kind it says, and one of the choices where there are choices. null counts as left out."""
    props = TOOL_MAP[name][2]
    unknown = sorted(set(args) - set(props))
    if unknown:
        raise PerificError(f'{name} has no argument {", ".join(unknown)} (it takes: {", ".join(props) or "none"})')
    for key, value in list(args.items()):
        kind = props[key]['type']
        if value is None:
            del args[key]
        elif not JSON_TYPES[kind](value):
            raise PerificError(f'{key} must be {"an" if kind[0] in "aeiou" else "a"} {kind}, not {json.dumps(value)[:40]}')
        elif 'enum' in props[key] and value not in props[key]['enum']:
            raise PerificError(f'{key} must be one of {", ".join(props[key]["enum"])}')


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(req, dict):
            continue
        rid = req.get('id')
        try:
            res = handle(req)
            if rid is not None:
                send({'jsonrpc': '2.0', 'id': rid, 'result': res})
        except LookupError as e:
            send({'jsonrpc': '2.0', 'id': rid, 'error': {'code': -32601, 'message': f'method not found: {e}'}})
        except Exception as e:  # noqa: BLE001
            if rid is not None:
                send({'jsonrpc': '2.0', 'id': rid, 'error': {'code': -32603, 'message': _scrub(str(e))}})


if __name__ == '__main__':
    main()
