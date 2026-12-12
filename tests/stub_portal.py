"""An in-process imitation of the Perific API, as far as the client reads it: the JSON login with
its one-hour token, the two ways the token is carried, and the reads. It also answers wrongly on
request, the way the real one can."""
import http.server
import json
import threading
import time

from . import site_data

READS = {('GET', '/getaccountoverview'), ('GET', '/getreporterssettingsforuser'),
         ('GET', '/getlatestsentreporterpacketsforuser'), ('GET', '/getuserlicenses'), ('GET', '/shield/state'),
         ('PUT', '/getlatestpackets'), ('PUT', '/getalarms'), ('PUT', '/getphasedata'), ('PUT', '/getreporterschemas')}


class Portal:
    def __init__(self):
        self.requests = []             # (method, path, how the token came: 'bearer' | 'x' | None, body)
        self.logins = 0
        self.tokens = set()
        self.password = 'hemligt-losenord'
        self.expire_next = False       # answer the next read 401 once, as an expired session does
        self.valid_seconds = 3600
        self.spoil = None              # 'html': answer a read with a web page; 'error': with a 500
        portal = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, status, body=None):
                raw = b'' if body is None else (body.encode() if isinstance(body, str) else json.dumps(body).encode())
                self.send_response(status)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _body(self):
                raw = self.rfile.read(int(self.headers.get('Content-Length') or 0))
                try:
                    return json.loads(raw) if raw else None
                except ValueError:
                    return raw.decode('utf-8', 'replace')

            def _handle(self, method):
                body = self._body()
                bearer = (self.headers.get('Authorization') or '').removeprefix('Bearer ')
                legacy = self.headers.get('X-Authorization')
                how = 'bearer' if self.headers.get('Authorization') else 'x' if legacy else None
                portal.requests.append((method, self.path, how, None if self.path == '/v2/auth/login' else body))
                if (method, self.path) == ('POST', '/v2/auth/login'):
                    portal.logins += 1
                    if not isinstance(body, dict) or body.get('username') != site_data.USER['username'] \
                            or body.get('password') != portal.password:
                        return self._send(401, {'message': 'Invalid credentials'})
                    token = f'tok-{portal.logins}'
                    portal.tokens.add(token)
                    stamp = lambda t: time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(t))        # noqa: E731
                    return self._send(200, {'tokenInfo': {'token': token, 'refreshToken': 'r', 'validFrom': stamp(time.time()),
                                                          'validTo': stamp(time.time() + portal.valid_seconds)},
                                            'user': site_data.USER})
                if (method, self.path) not in READS:
                    return self._send(404, {'StatusCode': 404, 'ErrorMessage': 'no such thing'})
                token = legacy if not self.path.startswith('/v2/') else bearer
                if token not in portal.tokens or how != 'x':
                    return self._send(401)
                if portal.expire_next:
                    portal.expire_next = False
                    portal.tokens.discard(token)
                    return self._send(401)
                if portal.spoil == 'html':
                    return self._send(200, '<html>maintenance</html>')
                if portal.spoil == 'error':
                    return self._send(500, {'statusCode': 500, 'message': 'Something went horribly wrong'})
                if self.path == '/getaccountoverview':
                    return self._send(200, site_data.OVERVIEW)
                if self.path == '/getreporterssettingsforuser':
                    return self._send(200, site_data.REPORTERS)
                if self.path == '/getlatestsentreporterpacketsforuser':
                    return self._send(200, site_data.SENT)
                if self.path == '/getuserlicenses':
                    return self._send(200, {'Licenses': [{'Name': 'EVIntegrationBasicV1', 'ActivationDate': '2025-03-01T09:00:00',
                                                          'ExpirationDate': '2100-01-01T00:00:00', 'Capabilities': []}]})
                if self.path == '/shield/state':
                    return self._send(200, {'EnergyBucket': {'Day': '2026-01-10', 'Level': 0.2}, 'EnergyPeaks': []})
                if self.path == '/getlatestpackets':
                    return self._send(200, site_data.packets(int(time.time() * 1000)))
                if self.path == '/getalarms':
                    return self._send(200, {'AlarmSettings': None, 'OfflineAlarms': [], 'TempHumidityAlarms': [], 'PlugAlarms': []})
                if self.path == '/getphasedata':
                    if not isinstance(body, dict) or body.get('ItemId') != site_data.METER:
                        return self._send(401)                       # someone else's meter: the real one says 401 too
                    return self._send(200, site_data.phase_rows(body.get('Resolution')))
                if self.path == '/getreporterschemas':
                    return self._send(204)
                return self._send(404)

            def do_GET(self):
                self._handle('GET')

            def do_PUT(self):
                self._handle('PUT')

            def do_POST(self):
                self._handle('POST')

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}'
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def reads(self):
        return [r for r in self.requests if r[1] != '/v2/auth/login']

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def config(self):
        return {'PERIFIC_API': self.url, 'PERIFIC_USER': site_data.USER['username'], 'PERIFIC_PASSWORD': self.password}
