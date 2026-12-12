import json
import os
import unittest

from perific import server

from . import site_data
from .stub_portal import Portal


def call(name, args=None, rid=1):
    return server.handle({'jsonrpc': '2.0', 'id': rid, 'method': 'tools/call', 'params': {'name': name, 'arguments': args}})


def data(result):
    return json.loads(result['content'][0]['text'])


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.portal = Portal()
        self.addCleanup(self.portal.close)
        cfg = self.portal.config()
        old = {k: os.environ.get(k) for k in cfg}
        os.environ.update(cfg)
        self.addCleanup(lambda: [os.environ.pop(k) if v is None else os.environ.__setitem__(k, v) for k, v in old.items()])
        server.reset()
        self.addCleanup(server.reset)

    def test_initialize_and_tool_list(self):
        init = server.handle({'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18'}})
        self.assertEqual(init['serverInfo']['name'], 'perific')
        self.assertIn('Everything here reads', init['instructions'])
        tools = server.handle({'id': 2, 'method': 'tools/list'})['tools']
        self.assertEqual(len(tools), 10)
        self.assertTrue(all(t['name'].startswith('perific_') for t in tools))
        self.assertTrue(all(t['annotations']['readOnlyHint'] and not t['annotations']['destructiveHint'] for t in tools))
        self.assertTrue(all(t['inputSchema']['additionalProperties'] is False for t in tools))

    def test_status(self):
        out = data(call('perific_status'))
        self.assertEqual(out['balancers'][0]['last_told_chargers']['available_current_a'], [9.0, 10.0, 12.0])
        self.assertEqual(out['meter']['name'], 'Brf Exempel mätare')

    def test_an_answer_is_reused_and_refresh_asks_again(self):
        call('perific_status')
        asked = len(self.portal.reads())
        call('perific_status')
        self.assertEqual(len(self.portal.reads()), asked)
        call('perific_status', {'refresh': True})
        self.assertGreater(len(self.portal.reads()), asked)

    def test_every_tool_answers(self):
        for name, args in (('perific_overview', {}), ('perific_meter', {}), ('perific_balancer', {}), ('perific_sent', {}),
                           ('perific_alarms', {}), ('perific_peaks', {}), ('perific_whoami', {}),
                           ('perific_history', {'start': '2026-01-10'}), ('perific_schedule', {})):
            result = call(name, args)
            self.assertNotIn('isError', result, name)
            self.assertTrue(data(result), name)
        self.assertEqual(data(call('perific_schedule'))['note'], 'no schedule is stored for this rule')
        self.assertEqual({r[0] for r in self.portal.reads()}, {'GET', 'PUT'})

    def test_history_gives_the_last_rows_and_says_so(self):
        out = data(call('perific_history', {'start': '2026-01-10', 'limit': 1}))
        self.assertEqual([r['time'] for r in out['rows']], ['2026-01-10 01:00:00'])
        self.assertIn('the last 1 of 2 rows', out['note'])

    def test_arguments_are_checked(self):
        for args, text in (({'device': 'x'}, 'has no argument device'), ({'meter': 5}, 'meter must be a string'),
                           ({'resolution': 'week'}, 'resolution must be one of minute, hour, day'),
                           ({'limit': 0}, 'limit must be at least 1'), ({'limit': 1.5}, 'limit must be an integer')):
            result = call('perific_history', args)
            self.assertTrue(result.get('isError'), args)
            self.assertIn(text, result['content'][0]['text'])
        self.assertTrue(call('perific_schedule', {'balancer': 5})['isError'])
        self.assertNotIn('isError', call('perific_meter', {'meter': None}))

    def test_unknown_tool_and_method(self):
        self.assertIn('unknown tool perific_set', call('perific_set')['content'][0]['text'])
        with self.assertRaises(LookupError):
            server.handle({'id': 3, 'method': 'resources/list'})
        self.assertIsNone(server.handle({'method': 'notifications/initialized'}))

    def test_an_error_never_carries_the_password(self):
        os.environ['PERIFIC_PASSWORD'] = 'fel-losenord-123'
        server.reset()
        result = call('perific_status')
        self.assertTrue(result['isError'])
        self.assertIn('Perific: the login was refused', result['content'][0]['text'])
        self.assertNotIn('fel-losenord-123', json.dumps(result))


if __name__ == '__main__':
    unittest.main()
