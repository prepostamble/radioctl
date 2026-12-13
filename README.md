# radioctl

radioctl is a Linux CLI and Python library for packet radios that implement
the experimental radioctl ABI. Discover radios, validate and apply profiles,
receive packets, run acquisition scans and inspect advertised TX limits.
The same interface supports different PHYs and devices with multiple radios.
Python 3.10 or later is required. The host package has no runtime dependencies
outside the Python standard library.

## Install

### Debian package

Download `radioctl_0.1.1-1_all.deb` from the [v0.1.1 release](https://github.com/prepostamble/radioctl/releases/tag/v0.1.1).
Run this from the directory containing the download.

```sh
sudo apt install ./radioctl_0.1.1-1_all.deb
```

Use `radioctl --version` to see the CLI version, entry point and loaded
package. If an older copy in `~/.local/bin` takes precedence, use
`/usr/bin/radioctl` to select the Debian-installed copy.

The optional `radioctl-reticulum` package requires radioctl 0.1.2 or newer.
See the [adapter installation and activation guide](adapters/reticulum/README.md#install-the-debian-packages).

### From source

From the repository checkout, install into a Python virtual environment.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
```

## Find your radio

Plug in your radio and list the compatible devices.

```sh
radioctl list
```

The first field on each line is the device path. Use it for `--device`
in the commands below. When the list shows a `/dev/serial/by-path/…` path,
use it to identify the same USB port across reconnects. `radioctl find`
is an alias for `radioctl list`.

```sh
radioctl capabilities --device /dev/ttyACM0
radioctl config explain --device /dev/ttyACM0
```

## Quick start

Check the CLI with a software-only radio.

```sh
radioctl conformance --virtual fsk --exercise-rx
```

From the source checkout, you can also try the ABI 1.2 UWB example.

```sh
radioctl conformance --virtual abi12-uwb --exercise-rx --profile examples/abi12-uwb-profile.json
```

## Receive packets

From the extracted [sample config ZIP](https://github.com/prepostamble/radioctl/releases/download/v0.1.1/radioctl-uk-lora-examples.zip),
open the `uk-lora` directory. Pick a profile that matches the traffic you
want to hear. This example listens to NEMesh.

```sh
radioctl config validate --device /dev/ttyACM0 --profile nemesh-rx.json
radioctl rx --device /dev/ttyACM0 --profile nemesh-rx.json --visual
```

Press Ctrl+C to stop. Omit `--visual` for JSON Lines output, or add
`--log capture.jsonl` to save events while watching the dashboard. For
Meshtastic, LoRaWAN and scanning, see the
[UK and EU LoRa examples](examples/uk-lora/README.md).

## Send a test packet

Run `radioctl list` on each host and use that radio's device path.
On the sender, check its capabilities and policy for a five-byte payload.

```sh
radioctl capabilities --device /dev/ttyACM0
radioctl tx-policy --device /dev/ttyACM0 --length 5
```

This example uses two radios that advertise the same fixed TX settings.
Check frequency and modulation settings on both. If the receiver advertises
different settings, supply a [matching RX profile](docs/radioctl-cli.md#portable-profiles)
with `--profile FILE` in place of `--tx-phy`. For a configurable sender,
select a profile supported by the sender and use the same profile on both.

**On the receiver**, start listening and wait for `RX READY`.

```sh
radioctl rx --device /dev/ttyACM0 --tx-phy --once --prefix 68656c6c6f
```

**On the sender**, if the policy reports a closed gate and the device supports
arming, follow the manufacturer's operating conditions before confirming
RF compliance and arming. [Operational restrictions](docs/radioctl-safety.md)

```sh
radioctl tx-policy --device /dev/ttyACM0 --arm --confirm-rf-compliance
```

Send one packet. `--wait` shows the delay when firmware defers a send
and checks again after the reported interval.

```sh
radioctl tx --device /dev/ttyACM0 --tx-phy --wait hello
```

The sender reports its TX completion. Check for a `Packet` event with
`"payload_hex": "68656c6c6f"` on the receiver to confirm delivery.
The receiver exits after the first packet matching the prefix.

## Share a radio between terminals

Run the optional daemon with `radioctld --device /dev/ttyACM0`.
The following commands can then run in separate terminals against the
same device.

```sh
radioctl rx --device /dev/ttyACM0 --profile nemesh-rx.json --visual
radioctl stats --device /dev/ttyACM0 --watch
radioctl capabilities --device /dev/ttyACM0
radioctl subscribe --device /dev/ttyACM0
```

Use `radioctl daemon status` to check the connection. The
[daemon guide](docs/radioctl-daemon.md) covers direct mode, policy queries,
USB reconnection, the optional user service, and Debian packaging.

## File transfer and remote administration

radioctl gives applications access to individual radio packets through
`rx`, `tx` and the [Python API](docs/radioctl-user-api.md). File
transfer and SSH require a separate application protocol. Before designing
one, check the packet size, fixed PHY and timing policy advertised by the
device. This command only queries the policy.

```sh
radioctl tx-policy --device /dev/ttyACM0 --length 32
```

- **Small files.** An application can split an authenticated transfer into
  numbered fragments, retransmit missing fragments, and return an
  authenticated receipt after verifying the full file. In the separate radio
  research checkout, start with
  `experiments/ssh_radio/guarded/qr_demo/README.md` for a two-device
  walkthrough using a prepared QR bitmap and a privately shared pair file.
  Start the receiver first, then the sender. The receiver verifies the
  bitmap and returns a completion reply. Use the demonstration's preflight
  to check whether your hardware and firmware match.
- **SSH and remote administration.** The SSH experiment in
  `experiments/ssh_radio/guarded/README.md` uses isolated local endpoints
  and replays their traffic under the guarded radio policy. Under the
  study's 32-byte packets and 40-second quiet interval, OpenSSH cold
  authentication had a median of about 71 minutes in the lossless
  reliable-carrier model.

## Build compatible firmware

The [firmware developer guide](docs/radioctl-firmware.md) walks through
generating a descriptor, implementing a serial endpoint and continuous RX,
and checking a device with radioctl. For a buildable reference, see the
[USB Controller Firmware](firmware/usb-controller/README.md) for CH552
controllers connected to an SX126x.

## Documentation

- [CLI and portable profiles](docs/radioctl-cli.md)
- [Experimental Reticulum and MeshChat adapter](adapters/reticulum/README.md)
- [Python API](docs/radioctl-user-api.md)
- [Base wire ABI](docs/radioctl-abi.md) and [ABI 1.2 extensions](docs/radioctl-abi-1.2.md)
- [Capability descriptors](docs/radioctl-descriptors.md) and [identifier registry](docs/radioctl-registry.md)
- [Firmware integration](docs/radioctl-firmware.md) and [conformance tests](docs/radioctl-conformance.md)
- [Transmission policy and operational restrictions](docs/radioctl-safety.md)

Run the regression suite from the checkout with
`python -m unittest discover -s tests`. The tests use virtual devices and a
Linux pseudo-terminal. This ABI is experimental.
