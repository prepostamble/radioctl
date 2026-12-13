# UK and EU LoRa receive examples

| Profile | Frequency | SF | BW | Coding rate | Sync | Preamble |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| NEMesh MeshCore | 869.618 MHz | 8 | 62.5 kHz | 4/8 | `0x12` | 32 |
| Meshtastic EU_868 LongFast | 869.525 MHz | 11 | 250 kHz | 4/5 | `0x2B` | 16 |
| LoRaWAN EU868 DR5 uplink | 868.1, 868.3 or 868.5 MHz | 7 | 125 kHz | 4/5 | `0x34` | 8 |

NEMesh uses the North East England EU/UK Narrow settings. The 32-symbol
preamble follows current MeshCore for SF8. Match the preamble of the node
under test if it runs firmware with a different setting. [NEMesh radio settings](https://wiki.nemesh.uk/wiki/Configuration) · [MeshCore preamble selection](https://github.com/meshcore-dev/MeshCore/blob/main/src/helpers/radiolib/RadioLibWrappers.h)

The Meshtastic profile targets the default EU_868 LongFast frequency slot.
Match the local mesh's modem preset and frequency if they differ. [Radio settings](https://meshtastic.org/docs/overview/radio-settings/) · [Packet and preamble settings](https://meshtastic.org/docs/overview/mesh-algo/)

There is one LoRaWAN profile per default EU868 channel. Each listens for DR5
uplinks at a single frequency. Other uplink data rates need the matching
spreading factor. [EU868 channels](https://www.thethingsnetwork.org/docs/lorawan/regional-limitations-of-rf-use/) · [LoRa Alliance regional data rates](https://lora-alliance.org/wp-content/uploads/2021/05/RP002-1.0.3-FINAL-1.pdf#page=26)

## Run the examples

From this directory, validate a profile against your radio, listen continuously
on one PHY, or use the mixed scan schedule. Replace `/dev/ttyACM0` with the
path shown by `radioctl find` if necessary.

```sh
radioctl config validate --device /dev/ttyACM0 --profile nemesh-rx.json
radioctl rx --device /dev/ttyACM0 --visual --profile nemesh-rx.json
radioctl scan --device /dev/ttyACM0 --visual --schedule uk-mixed-scan.json
```

Use one receive or scan command at a time. Ctrl+C stops it. The examples
deliver raw packets. Protocol parsing, decryption and network participation
require the corresponding protocol software.

The mixed schedule cycles through NEMesh, Meshtastic and the 868.1 MHz
LoRaWAN profile. It requires a radio that advertises `ACQUIRE`. The included
two-symbol CAD settings and acquisition windows are starting points. A
single radio visits one PHY at a time and can miss packets between visits.
For continuous coverage of one PHY, use `radioctl rx`.
