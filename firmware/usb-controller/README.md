# USB Controller Firmware

The [portable C firmware core](core/engine.h) implements the radioctl ABI
and operation lifecycle for one radio. The reference targets use a CH552,
USB CDC and an SX126x. The native targets use only C99 and generated headers.
No firmware build is required to install the Python host.

- [Implement a backend, platform or transport](PORTING.md)
- [Minimal frame-oriented receiver](examples/minimal/main.c)
- [Native virtual targets](examples/native/backend.h)
- [Validation and resource comparison](validation/README.md)

Run the host-side tests from this directory with Python 3.10+, Make and a C99 compiler.

```sh
make minimal
make native
make test CFLAGS='-fsanitize=undefined -fno-sanitize-recover=all'
```

## Targets

| Variant | Radio operation |
| --- | --- |
| `uk-869` | Fixed TX PHY at 869.525 MHz with a rolling airtime budget. Requires explicit arming and startup quarantine. |
| `legacy-868` | Fixed TX PHY at 868.100 MHz with a 40-second startup and inter-attempt guard. |
| `rx-433` | Receive-only configuration covering 430–440 MHz. |

The two TX variants request 0 dBm and limit the payload to 32 bytes.
The UK policy accounts for up to 360 seconds of charged airtime per rolling
hour. It retains the full 400 ms reservation for uncertain attempts and
starts a 3,961.012 device-second quarantine after controller reset.
USB reconnects preserve the ledger. Conducted power, occupied bandwidth,
emissions, clock tolerance and antenna performance require measurement
before enabling RF operation.

The USB product string is `USB Controller`. The protocol identifies the
receive-only variant as `USB Controller 433`. Profiles that match a device
by name must use the advertised identity. USB VID/PID and protocol
operations retain their existing values.

## Build and test

From the repository root, use Arduino CLI with the CH55xDuino 0.0.26 core
and Python 3.10 or later.

```sh
arduino-cli core install CH55xDuino:mcs51@0.0.26 \
  --additional-urls https://raw.githubusercontent.com/DeqingSun/ch55xduino/ch55xduino/package_ch55xduino_mcs51_index.json
make -C firmware/usb-controller
make -C firmware/usb-controller VARIANT=legacy-868
make -C firmware/usb-controller VARIANT=rx-433
make -C firmware/usb-controller test CFLAGS='-fsanitize=undefined -fno-sanitize-recover=all'
```

Each build writes `build/<variant>/usb_controller.ino.hex` and
`resources.json` here. The firmware expects the GPIO wiring defined in
[board.h](targets/controller/board.h). Changing wiring or radio modules requires independent
verification of the interlocks, RF switch, reference clock and power
configuration. The tests run on the host with simulated SPI, USB and timing.

## Licensing

The firmware source is provided under [GPL-2.0-only](COPYING) except
where a source file identifies a different license. The Semtech headers
and adapted command code carry their original
[BSD-3-Clause-Clear](COPYING.BSD) notices. The CH55xDuino core is obtained
separately by the build. [Semtech SX126x driver source](https://github.com/Lora-net/sx126x_driver)
