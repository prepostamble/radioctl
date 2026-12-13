# radioctl

radioctl is a Linux CLI and Python library for packet radios that implement
the experimental radioctl ABI. Discover radios, validate and apply profiles,
receive packets, run acquisition scans and inspect advertised TX limits.
The same interface supports different PHYs and devices with multiple radios.
Python 3.10 or later is required. The host package has no runtime dependencies
outside the Python standard library.

## Install and try it

From this checkout, install into an environment of your choice.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
radioctl conformance --virtual fsk --exercise-rx
radioctl conformance --virtual abi12-uwb --exercise-rx --profile examples/abi12-uwb-profile.json
```

The virtual checks run entirely in software. Discover a connected device with
`radioctl find`, then use its serial path and advertised settings.

```sh
radioctl info --device /dev/ttyACM0
radioctl config explain --device /dev/ttyACM0
radioctl rx --device /dev/ttyACM0 --profile examples/lora-rx.json --visual
```

For UK and EU LoRa receive profiles and a mixed scan schedule, see the
[example configurations](examples/uk-lora/README.md).

## USB controller firmware

Build the optional [USB Controller Firmware](firmware/usb-controller/README.md)
for a CH552 controller and compatible SX126x wiring.

## Documentation

- [CLI and portable profiles](docs/radioctl-cli.md)
- [Python API](docs/radioctl-user-api.md)
- [Base wire ABI](docs/radioctl-abi.md) and [ABI 1.2 extensions](docs/radioctl-abi-1.2.md)
- [Capability descriptors](docs/radioctl-descriptors.md) and [identifier registry](docs/radioctl-registry.md)
- [Firmware integration](docs/radioctl-firmware.md) and [conformance tests](docs/radioctl-conformance.md)
- [Transmission policy and operational restrictions](docs/radioctl-safety.md)

Run the regression suite from the checkout with
`python -m unittest discover -s tests`. The tests use virtual devices and a
Linux pseudo-terminal. The ABI is experimental.
