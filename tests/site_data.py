"""An INVENTED site for the tests: Brf Exempel, one meter, one load balancer rule, three chargers.
Nothing here belongs to a real installation."""
METER = 1700000000001
RULE = 1700000000002
INSTALLATION = '00000000-0000-4000-8000-000000000001'
USER = {'id': 990001, 'username': 'styrelsen@example.com', 'domain': 'Perific', 'mfaEnabled': False}

OVERVIEW = {
    'User': {'UserId': 990001, 'Username': 'styrelsen@example.com', 'Domain': 'Perific', 'CreationTime': '2025-01-01T10:00:00',
             'Capabilities': [{'Id': 12, 'Name': 'IntegrationZaptec'}]},
    'Items': [
        {'ItemId': METER, 'Name': 'Brf Exempel mätare', 'ItemType': 'Phase', 'ItemSubType': 'EM2One', 'ItemState': 'Active',
         'TimeZone': 'Europe/Stockholm', 'MacAddress': '02:00:00:00:00:01', 'CreationTime': '2025-01-02T10:00:00',
         'DeletionTime': None,
         'UserSettings': {'phase': {'voltage': 230, 'locationinfo': 'Elrum Exempelgatan 1', 'nodelist': [
             {'name': 'Exempel 1', 'type': 'H', 'fuselevel': 25,
              'phases': [{'active': 1}, {'active': 1}, {'active': 1}, {'active': 0}]}]}}},
        {'ItemId': RULE, 'Name': 'Zaptec Charge Control', 'ItemType': 'Reporter', 'ItemSubType': 'ZaptecReporter',
         'ItemState': 'Active', 'CreationTime': '2025-01-02T11:00:00', 'DeletionTime': None, 'UserSettings': {}},
        {'ItemId': 1700000000009, 'Name': 'NewItem', 'ItemType': 'None', 'ItemSubType': 'None', 'ItemState': 'Active',
         'CreationTime': '2025-02-01T09:00:00', 'DeletionTime': None, 'UserSettings': {}},
        {'ItemId': 1700000000008, 'Name': 'Gammal', 'ItemType': 'Charger', 'ItemSubType': 'ZaptecCharger',
         'ItemState': 'Active', 'CreationTime': '2025-01-03T09:00:00', 'DeletionTime': '2025-06-01T09:00:00',
         'UserSettings': {'ChargerId': 'ZPG990000', 'ReporterId': str(RULE), 'InstallationId': INSTALLATION}},
    ] + [
        {'ItemId': 1700000000010 + n, 'Name': f'Plats {n}', 'ItemType': 'Charger', 'ItemSubType': 'ZaptecCharger',
         'ItemState': 'Active', 'CreationTime': '2025-03-01T09:00:00', 'DeletionTime': None,
         'UserSettings': {'ChargerId': f'ZPG99000{n}', 'ReporterId': str(RULE), 'InstallationId': INSTALLATION}}
        for n in (3, 1, 2)],
    'Chargers': [],
}

REPORTERS = {
    'AmpGuardReporters': [], 'EaseeReporters': [],
    'ZaptecReporters': [{
        'SimpleSettings': {'PhaseCurrentOverride': [-1, -1, -1], 'ItemId': METER, 'MainsFuseLevel': 25, 'ChargerFuseLevel': 20,
                           'AllowedCurrent': 0, 'SafeModeCurrent': 6, 'DelayResume': 5, 'UseSchema': False, 'Test': False},
        'ComplexSettings': None,
        'UserSettings': {'Mode': 'Open', 'PreviousMode': 'Price', 'DoNotSend': False,
                         'SolarSettings': {'Enabled': False},
                         'PowerTariff': {'Enabled': True, 'Start': '06:00', 'End': '22:00', 'VirtualFuse': 16,
                                         'EnabledDays': [0, 1, 2, 3, 4]}},
        'ReporterId': RULE, 'InstallationId': INSTALLATION, 'AlgorithmType': 'Simple', 'DataType': 'Avg',
        'CreationTime': '2025-01-02T11:00:00', 'DeletionTime': None}],
}

SENT = {
    'AmpGuardPacketsList': [],
    'ZaptecPacketsList': [{
        'Function': 'UpdateCurrent', 'TimeStamp': '2026-01-10T12:00:10.1+01:00', 'ReporterId': RULE, 'StatusCode': 'OK',
        'Data': {'AvailableCurrentPhase1': 9.0, 'AvailableCurrentPhase2': 10.0, 'AvailableCurrentPhase3': 12.0}, 'Debug': [],
        'Info': {'VirtualFuse': True, 'Spider': False, 'Solar': False, 'ScheduleBlocking': False, 'Offline': False,
                 'ActualSent': '2026-01-10T11:58:00.5+01:00'}}],
}


def packets(now_ms):
    return [{'ItemId': METER, 'LatestPackets': {
        'PhaseRealTime': {'ts': now_ms - 5000, 'fw': '4.5.9-b', 'rssi': -60,
                          'data': {'dv': 2, 'hiavg': [7.0, 6.0, 4.0], 'huavg': [231.0, 230.0, 232.0]}},
        'PhaseMinute': {'ts': now_ms - 60000, 'fw': '4.5.9-b', 'rssi': -60,
                        'data': {'dv': 2, 'hiavg': [7.1, 6.1, 4.1], 'himin': [7, 6, 4], 'himax': [7.2, 6.2, 4.2],
                                 'huavg': [231, 230, 232], 'hwi': 1234.5, 'hwo': 0.0, 'xnew': 1}},
    }}]


def phase_rows(resolution):
    step = {'Hour': ('2026-01-10T01:00:00', '2026-01-10T00:00:00'), 'Minute': ('2026-01-10T00:01:00', '2026-01-10T00:00:00'),
            'Day': ('2026-01-11T00:00:00', '2026-01-10T00:00:00')}[resolution]
    row = {'dv': 2, 'hiavg': [3.0, 2.0, 1.0], 'himin': [0, 0, 0], 'himax': [9, 8, 7], 'huavg': [230, 230, 230],
           'hwpi': [0.5, 0.3, 0.1], 'hwpo': [0, 0, 0], 'hwi': 1000.9, 'hwo': 0}
    return [{'dt': '2026-01-10T00:00:00', 'data': [{'ts': step[0], 'data': row}, {'ts': step[1], 'data': row}]}]
