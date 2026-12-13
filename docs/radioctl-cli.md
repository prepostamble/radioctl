# Discover, configure and receive

Install the package with `python3 -m pip install .`. Use `radioctl --version`
to check the CLI version and loaded path.
Use a stable `/dev/serial/by-path/…` device path when several radios are
connected.
Most commands accept `--device` and `--radio`. The default is
`/dev/ttyACM0`, radio 0.

```sh
radioctl list
radioctl capabilities --device /dev/ttyACM0
radioctl config explain --device /dev/ttyACM0
radioctl config validate --profile examples/lora-rx.json
radioctl config diff --profile examples/lora-rx.json
radioctl config apply --profile examples/lora-rx.json --dry-run
radioctl config apply --profile examples/lora-rx.json
radioctl config get frequency
radioctl rx --profile examples/lora-rx.json --seconds 60
```

`radioctl capabilities` shows the negotiated packet limits, settings, and
advertised TX policy with names and units. Use `radioctl capabilities --json`
for the raw descriptor data. For live airtime availability, use
`radioctl tx-policy`.

## Live dashboard

```sh
radioctl rx --visual --profile examples/lora-rx.json
radioctl scan --visual --profile examples/lora-acquire.json
```

`--visual` shows recent activity, receive counters and the latest matching packet.
Scanning also shows the visit order and per-profile totals. Use `--schedule examples/lora-schedule.json` to pass multiple visits and `--order NAME,NAME` to override their order. Packet RSSI, SNR and
radio timings appear when the device supplies them. Scans run until you press
Ctrl+C and show the totals when they stop. Use `--seconds 60` for a timed scan.

With no profile or schedule, `scan` uses the current PHY or the
device's default PHY. If the device omits a standard LoRa acquisition
default, radioctl uses a 250 ms window, two CAD symbols, peak 22, and
minimum 10 where the advertised settings permit those values. Supply an
explicit profile or schedule for different thresholds or additional arguments.

When stdout is piped or redirected, JSONL still goes to stdout and the dashboard
uses stderr if it is a terminal. When both streams are redirected, the command
uses its standard output format. `--log FILE` and `--raw FILE` remain available
for recording events and received serial bytes.

Use a profile with settings supported by the device you discovered.
The examples above target compatible LoRa receivers. For an unfamiliar
device, start with `config explain` and choose its modulation and
supported values. The command shows names, purpose, units, constraints,
defaults and current readback. To edit a value, preserve spaces in
quoted quantities:

```sh
radioctl config set 'frequency=868.1 MHz' 'bandwidth=125 kHz' --dry-run
radioctl config set 'frequency=868.1 MHz' 'bandwidth=125 kHz'
radioctl config show --json
radioctl config export > my-profile.json
```

`config set` merges named changes with the committed configuration or
discovered defaults. If a device has several modulations, use
`--modulation` to choose. `config edit` prompts for discovered values in
a terminal. Dependency constraints are still checked on the completed
set. Apply may briefly activate RX to confirm a commit, then returns
to idle. A profile requiring a currently unavailable operation is
reported explicitly. Validation and dry-run only query the device.

Most configuration commands accept `--json`. Structured errors contain
a category, message and available details such as parameter, requested
value, permitted values and units. `config explain --json` exposes the
dynamic parameter list for automation. Source `radioctl.bash` from the
ZIP if you want static Bash command completion.

## Portable profiles

Portable JSON profiles express settings independently of the hardware descriptor. See the
[profile example](../examples/lora-rx.json) and the
[acquisition example](../examples/lora-acquire.json).

- `schema` is 1. `name` and `modulation` are required, and `description`
  is optional. `parameters` maps the discovered portable names to values.
- JSON integers are canonical units. A string quantity uses explicit,
  case-sensitive units where applicable, such as `868 MHz`, `62.5 kHz`,
  `22 dBm` or `250 ms`. The device decides whether that value is
  permitted. Floating JSON numbers, ambiguous units, excess precision and
  integer overflow are rejected. Dimensionless hex such as `0x12` is a
  string. Boolean parameters take JSON booleans.
- `requires` can specify `operations`, `metadata`, `extensions`,
  `minimum_abi_minor` and an optional exact `device` identity when model
  dependence is intentional. Including `tx` also checks manufacturer TX
  configuration constraints. Requirements never initiate an operation.
- `operations` contains optional named operation preferences. They are
  validated with the profile. `rx` consumes its RX preferences and
  `radioctl scan --profile FILE` consumes ACQUIRE preferences. The
  configuration-only commands report preferences without running them.

Use `--profile FILE` for a portable JSON PHY. Without a profile, the CLI
uses a committed configuration when available, then device-advertised
defaults. TX uses the advertised fixed TX PHY when present. Verified
`config apply` requires effective readback.

Devices using another ABI implementation can be checked with
`radioctl conformance --device PATH`. For the virtual devices, try
`radioctl conformance --virtual fsk --exercise-rx`. ABI and device
validation commands have no transmit step. See
[operational restrictions](radioctl-safety.md).

## ABI 1.2 channels, wide frequencies and packet formats

Try discovery and verified RX in the independent fixture from this checkout.

```bash
python3 -m radioctl conformance --virtual abi12-uwb --exercise-rx \
  --profile examples/abi12-uwb-profile.json
python3 -m radioctl conformance --virtual abi12-tx
```

On a device with that channel and frequency schema, use the same profile to
validate, preview and apply. `config explain --json` reports `wire_bits`,
`channel_plans`, `constraints` and `packet_formats`.

```bash
radioctl config explain --json
radioctl config set 'channel=9' 'frequency=7.9872 GHz' --dry-run
radioctl config validate --profile examples/abi12-uwb-profile.json
radioctl config diff --profile examples/abi12-uwb-profile.json
radioctl config apply --profile examples/abi12-uwb-profile.json
radioctl config get frequency
radioctl config export > configured-radio.json
```

For a channel-only interface, set `channel-plan` and `channel` from
`config explain`. When a device exposes both a channel and a frequency,
supply the matching values together. A profile may require `tx` to check its
operation-specific constraints without sending a packet. `config explain`
shows which packet format applies to RX, ACQUIRE or TX. An explicit
`radioctl tx --json …` exceeding the selected format reports
`packet_length` with the format and maximum.

`config show --json` distinguishes `descriptor`, `committed`, `effective`
and `unavailable` confirmation. A committed-only radio can be inspected and can
support radio operations. Verified apply requires actual effective readback.
An RX command on a TX-only radio returns `unsupported_operation` before
starting an operation. [Compatibility and migration](radioctl-migrate-1.2.md)

## Device-managed TX airtime

`radioctl tx-policy --device PATH --length 32` shows the gate state,
waiting time and estimated airtime charge for a 32-byte packet. Legacy
devices report their fixed quiet interval. Use `--human` to request the
terminal summary with redirected output. Piped output and `--json` include
the raw policy data and advertised fixed TX configuration.

`--tx-phy` selects the advertised fixed PHY for `rx` or `tx`. `tx --wait`
reports pauses on stderr and follows device-reported retry intervals.
It retries explicit airtime deferrals and leaves uncertain send attempts
for the operator to inspect.
An arm requires both `--arm` and `--confirm-rf-compliance`, separately from
any TX command. Follow the device manufacturer's operating conditions and
see the [operational restrictions](radioctl-safety.md).
