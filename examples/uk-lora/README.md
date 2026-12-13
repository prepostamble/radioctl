# UK and EU LoRa receive profiles

Use these profiles with a LoRa radio that supports the radioctl ABI. Choose
continuous RX to listen on one setting, or use the mixed schedule to visit
NEMesh, Meshtastic and LoRaWAN in turn.

## Start listening

If you downloaded `radioctl-uk-lora-examples.zip`, extract it and open the
`uk-lora` directory. The commands below also work from `examples/uk-lora`
in a source checkout.

Plug in your radio and list compatible devices.

```sh
radioctl list
```

Copy the first field on the line for your radio. Replace the example path
below with that value, including the full `/dev/serial/by-path/…` path if
one is shown.

```sh
radioctl_device=/dev/ttyACM0
```

Validate the NEMesh profile against the device, then start continuous RX
with the live dashboard.

```sh
radioctl config validate --device "$radioctl_device" --profile nemesh-rx.json
radioctl rx --device "$radioctl_device" --profile nemesh-rx.json --visual
```

Use the filename from the table for a different profile. Press Ctrl+C to
stop before starting another receive or scan command.

## Choose a profile

| Network | Profile | MHz | SF | BW | CR | Sync | Preamble symbols |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| NEMesh MeshCore | [nemesh-rx.json](nemesh-rx.json) | 869.618 | 8 | 62.5 kHz | 4/8 | `0x12` | 32 |
| Meshtastic EU_868 LongFast | [meshtastic-longfast-rx.json](meshtastic-longfast-rx.json) | 869.525 | 11 | 250 kHz | 4/5 | `0x2B` | 16 |
| LoRaWAN EU868 DR5 uplink | [lorawan-eu868-868100-rx.json](lorawan-eu868-868100-rx.json) | 868.100 | 7 | 125 kHz | 4/5 | `0x34` | 8 |
| LoRaWAN EU868 DR5 uplink | [lorawan-eu868-868300-rx.json](lorawan-eu868-868300-rx.json) | 868.300 | 7 | 125 kHz | 4/5 | `0x34` | 8 |
| LoRaWAN EU868 DR5 uplink | [lorawan-eu868-868500-rx.json](lorawan-eu868-868500-rx.json) | 868.500 | 7 | 125 kHz | 4/5 | `0x34` | 8 |

- **NEMesh** uses the North East England EU/UK Narrow settings. The
  example uses the 32-symbol preamble in current MeshCore for SF8. Match the
  sender's preamble if its firmware uses a different setting.
  [NEMesh radio settings](https://wiki.nemesh.uk/wiki/Configuration) · [MeshCore preamble selection](https://github.com/meshcore-dev/MeshCore/blob/main/src/helpers/radiolib/RadioLibWrappers.h)
- **Meshtastic** uses the default EU_868 LongFast frequency slot. Match
  the local mesh's preset and frequency if they differ.
  [Radio settings](https://meshtastic.org/docs/overview/radio-settings/) · [Packet and preamble settings](https://meshtastic.org/docs/overview/mesh-algo/)
- **LoRaWAN** has one file per default EU868 uplink channel, all at DR5.
  For other uplink data rates, match the expected spreading factor and
  bandwidth.
  [EU868 channels](https://www.thethingsnetwork.org/docs/lorawan/regional-limitations-of-rf-use/) · [Regional data rates](https://lora-alliance.org/wp-content/uploads/2021/05/RP002-1.0.3-FINAL-1.pdf#page=26)

## Scan several profiles

The [mixed schedule](uk-mixed-scan.json) visits NEMesh, Meshtastic LongFast
and LoRaWAN DR5 at 868.1 MHz in that order. The radio must advertise
`ACQUIRE`. A single radio visits one PHY at a time and can miss packets
between visits.

```sh
radioctl scan --device "$radioctl_device" --schedule uk-mixed-scan.json --visual
```

To visit only the two mesh profiles, add
`--order nemesh,meshtastic-longfast`. Add `--seconds 60` to run a timed
scan. The schedule's two-symbol CAD settings and 250 ms acquisition windows
are starting points you can tune for a particular receiver.

## Check what came in

The dashboard's `RX` counter counts delivered packets. `Hits` counts
reported activity detections. Use `--log capture.jsonl` with either command
to save events. A `Packet` record includes the raw payload as `payload_hex`.
Protocol decoding and decryption require separate software.

If the radio rejects a profile, use
`radioctl config explain --device "$radioctl_device"` to see the settings
it advertises. If reception stays quiet, start with continuous RX on a
known sender's frequency and PHY to avoid gaps between scan visits.

To check a profile without a connected radio, run the software-only test.

```sh
radioctl conformance --virtual lora-scan --exercise-rx --profile nemesh-rx.json
```
