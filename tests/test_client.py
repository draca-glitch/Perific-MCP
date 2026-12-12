import contextlib
import datetime
import io
import unittest

from perific import client
from perific.client import Perific, PerificError

from . import site_data
from .stub_portal import Portal


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.portal = Portal()
        self.addCleanup(self.portal.close)
        self.p = Perific(self.portal.config())

    def test_overview_sorts_the_items_and_skips_deleted_ones(self):
        o = self.p.overview()
        self.assertEqual(o['account']['username'], 'styrelsen@example.com')
        self.assertEqual([m['name'] for m in o['meters']], ['Brf Exempel mätare'])
        self.assertEqual(o['meters'][0]['location'], 'Elrum Exempelgatan 1')
        self.assertEqual(o['meters'][0]['nodes'], [{'name': 'Exempel 1', 'type': 'H', 'fuse_a': 25, 'phases': 3}])
        self.assertEqual([b['id'] for b in o['balancers']], [site_data.RULE])
        self.assertEqual(sorted(c['name'] for c in o['chargers']), ['Plats 1', 'Plats 2', 'Plats 3'])
        self.assertEqual(o['chargers'][0]['balancer_id'], site_data.RULE)
        self.assertEqual([x['name'] for x in o['other']], ['NewItem'])
        self.assertNotIn('Capabilities', str(o))

    def test_the_token_goes_in_the_header_the_older_paths_take(self):
        self.p.overview()
        self.assertEqual([r[:3] for r in self.portal.requests],
                         [('POST', '/v2/auth/login', None), ('GET', '/getaccountoverview', 'x')])

    def test_one_login_serves_several_reads(self):
        self.p.overview()
        self.p.sent()
        self.p.alarms()
        self.assertEqual(self.portal.logins, 1)

    def test_an_expired_session_gets_one_new_login(self):
        self.p.overview()
        self.portal.expire_next = True
        self.assertEqual(len(self.p.overview()['chargers']), 3)
        self.assertEqual(self.portal.logins, 2)

    def test_a_token_past_its_time_is_renewed_before_the_request(self):
        self.p.overview()
        self.p._valid_to = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=30)
        self.p.overview()
        self.assertEqual(self.portal.logins, 2)
        self.assertEqual(self.portal.requests[-1][2], 'x')

    def test_a_meter_of_someone_else_is_refused_after_exactly_one_new_login(self):
        self.p.overview()
        with self.assertRaisesRegex(PerificError, r'refused \(401\)'):
            self.p.read('phase', {'ItemId': 1, 'Resolution': 'Hour'})
        self.assertEqual(self.portal.logins, 2)

    def test_a_refusal_right_after_a_new_login_is_not_tried_again(self):
        self.p.overview()
        self.p._valid_to = datetime.datetime.now(datetime.timezone.utc)
        with self.assertRaisesRegex(PerificError, r'refused \(401\)'):
            self.p.read('phase', {'ItemId': 1, 'Resolution': 'Hour'})
        self.assertEqual(self.portal.logins, 2)

    def test_a_wrong_password_is_said_without_the_password(self):
        cfg = self.portal.config()
        cfg['PERIFIC_PASSWORD'] = 'fel-losenord-123'
        with self.assertRaises(PerificError) as c:
            Perific(cfg).overview()
        self.assertIn('login was refused (401)', str(c.exception))
        self.assertNotIn('fel-losenord-123', str(c.exception))

    def test_no_login_configured(self):
        with self.assertRaisesRegex(PerificError, 'PERIFIC_USER'):
            Perific({'PERIFIC_API': self.portal.url}).overview()

    def test_the_api_must_be_https_unless_local(self):
        with self.assertRaisesRegex(PerificError, 'https'):
            Perific({'PERIFIC_API': 'http://example.com'})
        Perific({'PERIFIC_API': 'https://example.com'})

    def test_every_request_this_client_can_make_reads(self):
        for name, (method, path) in client.READS.items():
            self.assertTrue(path.startswith('get') or path == 'shield/state', name)
            for word in ('set', 'add', 'update', 'delete', 'share', 'start', 'stop', 'charging', 'create', 'activate'):
                self.assertNotIn(word, path.replace('getreporterssettingsforuser', '').replace('state', ''), name)
        with self.assertRaises(KeyError):
            self.p.read('setitemname')

    def test_meter_by_name_id_or_alone(self):
        self.assertEqual(self.p.meter()['id'], site_data.METER)
        self.assertEqual(self.p.meter('exempel MATARE')['id'], site_data.METER)
        self.assertEqual(self.p.meter(str(site_data.METER))['id'], site_data.METER)
        with self.assertRaisesRegex(PerificError, "no meter matches 'annan'; there are: Brf Exempel mätare"):
            self.p.meter('annan')

    def test_live_reading_with_its_age_and_unknown_codes_kept(self):
        live = self.p.live()
        self.assertEqual(live['now']['current_avg_a'], [7.0, 6.0, 4.0])
        self.assertEqual(live['now']['voltage_avg_v'], [231.0, 230.0, 232.0])
        self.assertLess(live['now']['age_seconds'], 30)
        self.assertRegex(live['now']['at_utc'], r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$')
        self.assertEqual(live['last_minute']['meter_in_kwh'], 1234.5)
        self.assertEqual(live['last_minute']['other'], {'xnew': 1})
        self.assertEqual(live['now']['power_kva_per_phase'], [1.617, 1.38, 0.928])
        self.assertEqual(live['now']['power_kva_total'], 3.925)
        self.assertEqual(live['meter']['firmware'], '4.5.9-b')
        self.assertNotIn('last_hour', live)

    def test_the_codes_of_other_meter_generations(self):
        self.assertEqual(client._values({'iavg': [1.0, 2.0, 3.0], 'uavg': [230, 230, 230], 'eyepavg': [500.0], 'dv': 1}),
                         {'current_avg_a': [1.0, 2.0, 3.0], 'voltage_avg_v': [230, 230, 230], 'optical_power_w': [500.0],
                          'power_kva_per_phase': [0.23, 0.46, 0.69], 'power_kva_total': 1.38})
        self.assertEqual(client._values({'hiavg': [5.0], 'iavg': [1.0]})['current_avg_a'], [5.0])
        self.assertNotIn('power_kva_total', client._values({'hiavg': [5.0, None, 1], 'huavg': [230, 230, 230]}))

    def test_balancer_settings(self):
        b = self.p.balancers()
        self.assertEqual(len(b), 1)
        b = b[0]
        self.assertEqual((b['chargers_of'], b['mains_fuse_a'], b['charger_fuse_a'], b['safe_mode_current_a']),
                         ('Zaptec', 25, 20, 6))
        self.assertEqual(b['power_tariff'], {'enabled': True, 'from': '06:00', 'until': '22:00', 'virtual_fuse_a': 16,
                                             'days': [0, 1, 2, 3, 4]})
        self.assertEqual(b['meter'], {'id': site_data.METER, 'name': 'Brf Exempel mätare'})
        self.assertEqual(b['chargers'], ['Plats 1', 'Plats 2', 'Plats 3'])
        self.assertIsNone(b['phase_current_override'])
        self.assertEqual((b['mode'], b['sending_stopped'], b['name']), ('Open', False, 'Zaptec Charge Control'))

    def test_what_was_last_sent_and_why(self):
        s = self.p.sent()
        self.assertEqual(s, [{'balancer_id': site_data.RULE, 'to': 'Zaptec', 'what': 'UpdateCurrent', 'status': 'OK',
                              'calculated_at': '2026-01-10T12:00:10.1+01:00', 'last_sent_at': '2026-01-10T11:58:00.5+01:00',
                              'available_current_a': [9.0, 10.0, 12.0], 'because': ['VirtualFuse']}])

    def test_status_puts_reading_rule_and_last_word_together(self):
        s = self.p.status()
        self.assertEqual(s['now']['current_avg_a'], [7.0, 6.0, 4.0])
        rule = s['balancers'][0]
        self.assertEqual(rule['chargers'], 3)
        self.assertEqual(rule['power_tariff']['virtual_fuse_a'], 16)
        self.assertEqual(rule['last_told_chargers']['available_current_a'], [9.0, 10.0, 12.0])
        self.assertEqual(rule['last_told_chargers']['because'], ['VirtualFuse'])

    def test_history_asks_for_the_day_in_the_meters_time_and_sorts_the_rows(self):
        h = self.p.history(start='2026-01-10')
        body = self.portal.requests[-1][3]
        self.assertEqual(body, {'ItemId': site_data.METER, 'StartTime': '2026-01-10T00:00:00+01:00',
                                'EndTime': '2026-01-11T00:00:00+01:00', 'Resolution': 'Hour', 'GroupBy': 'Day',
                                'TimeZone': 'Europe/Stockholm'})
        self.assertEqual(self.portal.requests[-1][:2], ('PUT', '/getphasedata'))
        self.assertEqual([r['time'] for r in h['rows']], ['2026-01-10 00:00:00', '2026-01-10 01:00:00'])
        self.assertEqual(h['rows'][0]['energy_in_kwh_per_phase'], [0.5, 0.3, 0.1])
        self.assertEqual((h['from'], h['until'], h['count']), ('2026-01-10 00:00', '2026-01-11 00:00', 2))

    def test_history_in_summer_time_carries_the_summer_offset(self):
        self.p.history(start='2026-07-01T10:00', end='2026-07-01T12:00', resolution='minute')
        body = self.portal.requests[-1][3]
        self.assertEqual((body['StartTime'], body['EndTime'], body['Resolution']),
                         ('2026-07-01T10:00:00+02:00', '2026-07-01T12:00:00+02:00', 'Minute'))

    def test_history_by_day_groups_by_month(self):
        self.p.history(start='2026-01-01', end='2026-02-01', resolution='day')
        self.assertEqual(self.portal.requests[-1][3]['GroupBy'], 'Month')

    def test_history_refuses_what_it_cannot_ask(self):
        for kwargs, text in (({'start': '2026-01-10', 'end': '2026-01-11', 'resolution': 'minute'}, 'at most 6 hours'),
                             ({'start': '2026-01-01', 'end': '2026-03-01'}, 'at most 31 days'),
                             ({'start': '2026-01-10', 'end': '2026-01-10'}, 'end must be after start'),
                             ({'start': 'igår'}, 'start must be a day'),
                             ({'end': '2026-01-10'}, 'end without start'),
                             ({'resolution': 'week'}, 'resolution must be one of')):
            with self.assertRaisesRegex(PerificError, text):
                self.p.history(**kwargs)
        self.assertEqual([r for r in self.portal.reads() if r[1] == '/getphasedata'], [])

    def test_no_schedule_is_none(self):
        self.assertIsNone(self.p.schedule(site_data.RULE))

    def test_whoami(self):
        w = self.p.whoami()
        self.assertEqual((w['username'], w['two_factor'], w['licenses'][0]['name']),
                         ('styrelsen@example.com', False, 'EVIntegrationBasicV1'))
        self.assertRegex(w['session_valid_to_utc'], r'Z$')

    def test_a_web_page_or_an_error_instead_of_an_answer(self):
        self.portal.spoil = 'html'
        with self.assertRaisesRegex(PerificError, 'not JSON'):
            self.p.overview()
        self.portal.spoil = 'error'
        with self.assertRaisesRegex(PerificError, 'answered 500'):
            self.p.overview()

    def test_a_portal_that_is_not_there(self):
        self.portal.close()
        with self.assertRaisesRegex(PerificError, 'did not answer'):
            self.p.overview()

    def test_command_line(self):
        import os
        cfg = self.portal.config()
        old = {k: os.environ.get(k) for k in cfg}
        os.environ.update(cfg)
        self.addCleanup(lambda: [os.environ.pop(k) if v is None else os.environ.__setitem__(k, v) for k, v in old.items()])
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(client.main(['sent']), 0)
            self.assertEqual(client.main(['meter', 'annan']), 1)
        self.assertIn('"available_current_a"', out.getvalue())
        self.assertIn('perific: no meter matches', err.getvalue())


if __name__ == '__main__':
    unittest.main()
