# Perific-MCP

Unofficial client and MCP server for the Perific portal (formerly Enegic): the power meter of a
property and the load balancer that limits its EV chargers from what the meter measures.

It answers the half of "why is charging slow" that the chargers' own system cannot: what the meter
measured, how the balancer is set, and what it last told the chargers and why.

Version 0.1.0 only reads. Nothing can be changed from here.

Not affiliated with Perific Technologies AB. The portal has no published API; this talks to the
one its own web app uses, which can change without notice (see `docs/protocol.md`).

## Install

Python 3.9 or newer, standard library only.

    pip install .

or run it from the checkout with `PYTHONPATH` set to it.

## Configure

    mkdir -p ~/.config/perific-mcp
    cp secrets.env.example ~/.config/perific-mcp/secrets.env    # the portal login
    chmod 600 ~/.config/perific-mcp/secrets.env

`PERIFIC_SECRETS` and `PERIFIC_SETTINGS` name other files. See `settings.env.example`.

## Command line

    perific status                      # reading, rule, what the chargers were last told
    perific meter                       # latest readings
    perific history --start 2026-01-10  # that day, by hour
    perific history --resolution minute # the last hour, by minute
    perific history --resolution day    # the last 30 days
    perific balancer                    # every setting of the load balancer rules
    perific sent | alarms | peaks | overview | whoami
    perific schedule <rule id>

## MCP server

    claude mcp add perific -s user -e PERIFIC_SECRETS=/path/to/secrets.env -- perific-mcp

| Tool | Answers |
|---|---|
| `perific_status` | The current per phase, the rule, and what it last told the chargers and why |
| `perific_overview` | Meters, load balancer rules and chargers on the account |
| `perific_meter` | Latest readings: now, last minute, hour and day |
| `perific_history` | Readings over a period by minute, hour or day |
| `perific_balancer` | Every setting of the rules: fuses, safe mode, mode, power tariff |
| `perific_sent` | The last instruction to the chargers' cloud and its reasons |
| `perific_alarms` | Alarms set up on the account |
| `perific_schedule` | The schedule of a rule |
| `perific_peaks` | Power peaks kept for the power tariff |
| `perific_whoami` | The login, its session and licences |

An answer of the portal is reused for 30 seconds (`PERIFIC_CACHE`); `refresh: true` asks again.

## What a reading means

Currents are amperes per phase `[L1, L2, L3]`, voltages are volts, energy is kWh. Times are the
meter's own time zone unless a field says `utc`. `power_kva_...` is current times voltage, worked out here. `available_current_a` is what the chargers may
draw together on each phase. `because` lists what shaped it: `VirtualFuse` means the power tariff
limit holds the chargers back, `Offline` that the meter is not reporting.

## Safety

The portal's API reads with GET, PUT and POST alike, so the client does not go by method: it can
make the login request and the nine requests listed in `READS` in `perific/client.py`, and no
other. A test checks that none of them is a changing call.

## Tests

    python3 -W error -m unittest discover -s tests -t .

They run against an in-process imitation of the portal with an invented site.

## License

MIT
