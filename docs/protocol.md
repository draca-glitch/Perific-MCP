# The Perific API as this client uses it

Observed in December 2026 from the portal's own web app (`appnext.perific.com`, an Angular
application whose script carries a table of endpoint names) and from its answers. Nothing here is
published by Perific; treat every line as "was so when looked at".

## Address and login

- API: `https://api.perific.com` (a test system exists beside it; not used).
- `POST v2/auth/login` with `{"username", "password"}` answers
  `{"tokenInfo": {"token", "refreshToken", "validFrom", "validTo"}, "user": {...}}`.
  A token was valid for one hour. A wrong password was never tried against the real portal.
- Paths that start with `v2/` take `Authorization: Bearer <token>`; all others take
  `X-Authorization: <token>` (no "Bearer").
- An older login also exists, `PUT createtoken` with the same body, answering `TokenInfo` with a
  token valid for a year (seen in the Home Assistant integration Pokeyo-AB/homeassistant-perific,
  not tried here). This client uses the login the web app uses.
- `v2/auth/refresh` exists (`{"token", "refreshToken"}`); this client logs in again instead.
- A request for an item that is not the account's answers 401 with an empty body, the same as an
  expired session would. So a 401 gets one new login, and a second 401 is reported as a refusal.

## Reads over every method

The API does not follow the usual meaning of methods: lists and histories are fetched with PUT or
POST as often as with GET. The client therefore has a fixed table of what it may ask.

| Name | Request | Body | Answer |
|---|---|---|---|
| overview | `GET getaccountoverview` | | `User`, `Items` (meters, rules, chargers), `Chargers` |
| reporters | `GET getreporterssettingsforuser` | | one list of rules per charger brand, `<Brand>Reporters` |
| sent | `GET getlatestsentreporterpacketsforuser` | | one list per brand, `<Brand>PacketsList` |
| licenses | `GET getuserlicenses` | | `Licenses` |
| peaks | `GET shield/state` | | `EnergyBucket`, `EnergyPeaks` |
| packets | `PUT getlatestpackets` | `{"IncludeSharedItems": true}` | per item: `PhaseRealTime`, `PhaseMinute`, `PhaseHour`, `PhaseDay` |
| alarms | `PUT getalarms` | none | `AlarmSettings`, `OfflineAlarms`, ... |
| phase | `PUT getphasedata` | see below | groups of rows |
| schedule | `PUT getreporterschemas` | `{"ItemId": <rule id>}` | 204 when there is none |

`GET getalarms` answers 405.

## History (`getphasedata`)

    {"ItemId": <meter id>, "StartTime": "2026-01-10T00:00:00+01:00", "EndTime": "2026-01-11T00:00:00+01:00",
     "Resolution": "Hour", "GroupBy": "Day", "TimeZone": "Europe/Stockholm"}

`Resolution` is `Minute` or `Hour` (with `GroupBy` `Day`) or `Day` (with `GroupBy` `Month`). The web
app sends minute requests as a form with `DatabaseType=Scylla`; plain JSON without it is answered
the same. `Resolution` `Realtime` answered 500 and is not used: the current reading comes from
`getlatestpackets`. The answer is `[{"dt": <start of group>, "data": [{"ts": <local time>, "data": {...}}]}]`,
times without offset in the requested time zone.

## The codes of a reading

Understood from the numbers, not from documentation:

| Code | Read as | Why |
|---|---|---|
| `hiavg`, `himin`, `himax` | current per phase, ampere: average, lowest, highest | match the fuse sizes and each other |
| `huavg` | voltage per phase, volt | around 230 to 240 |
| `hwpi`, `hwpo` | energy in and out per phase in the period, kWh | the three `hwpi` of an hour add up to the growth of `hwi` |
| `hwi`, `hwo` | the meter's running total in and out, kWh | grows by the period's energy |
| `dv` | unknown, always 2 | left out |

Other generations of the meter send `iavg` and `uavg` (the same without the `h`), and a first
generation optical reader sends `eyeemin`, `eyeemax` (its energy counter in watt-seconds) and
`eyepavg` (power in W); those names come from the Home Assistant integration, no such meter was
seen here. `power_kva_...` in an answer is this client's own sum, current times voltage.

The leading `h` is taken to be the node type (the meter's first node is of type `H`); other node
types may carry other letters. A code that is not in the table is given under `other`.

Packets carry `ts` as epoch milliseconds (UTC), `fw` (firmware) and `rssi`.

## The load balancer rule

`SimpleSettings`: `ItemId` (the meter it listens to), `MainsFuseLevel`, `ChargerFuseLevel`,
`SafeModeCurrent`, `DelayResume`, `AllowedCurrent`, `PhaseCurrentOverride` (`[-1,-1,-1]` = none),
`UseSchema`, `Test`. `UserSettings`: `Mode` (`Open`, `Price`, ...), `PreviousMode`, `DoNotSend`,
`PowerTariff` (`Enabled`, `Start`, `End`, `VirtualFuse`, `EnabledDays`), `SolarSettings`.

A sent packet: `Function` (`UpdateCurrent`), `TimeStamp` (when it was calculated), `StatusCode`,
`Data.AvailableCurrentPhase1..3`, and `Info` with one boolean per reason (`VirtualFuse`, `Spider`,
`Solar`, `ScheduleBlocking`, `Offline`, `OverrideTimeToSend`) and `ActualSent` (when a value last
went out; the rule calculates far more often than it sends).

## Not used

Everything that changes something (`set...`, `addupdate...`, `delete...`, `share...`, the charger
start/stop calls). The charger state calls under `zaptec/` answered 404 for the ids tried.
