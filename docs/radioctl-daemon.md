# Share a radio with radioctld

`radioctld` keeps the physical serial session open and serves local clients
over a Unix socket. Each physical device has its own worker and negotiated
firmware ABI session. The worker serializes commands, caches the negotiated
descriptor, and publishes decoded events. Compatible CLI commands use the
daemon automatically. `--direct` opens the serial port explicitly and still
respects its exclusive lock.

## Start the daemon

Run as your regular user with access to the serial devices. Prefer a stable
`/dev/serial/by-path/…` name from `radioctl list`. Repeat `--device`
for additional physical radios.

```sh
radioctld --device /dev/ttyACM0
```

The equivalent foreground command is `radioctl daemon run --device /dev/ttyACM0`.
Use `radioctl daemon status` to list managed devices and
`radioctl daemon stop` to stop the daemon. Without a daemon managing a device,
the normal CLI falls back to serial access. `--socket PATH` requires that
daemon for the command. Set `RADIOCTL_SOCKET` to change the default.

## Observe and control independently

Start continuous RX in one terminal.

```sh
radioctl rx --device /dev/ttyACM0 --profile nemesh-rx.json --visual
```

Use a second terminal for shared counters. Add `--fresh` to query firmware
`STATUS` along with each snapshot. The cached event counters and the
timestamped hardware status are identified separately. `--json` emits
one object per sample.

```sh
radioctl stats --device /dev/ttyACM0 --watch
```

Other terminals can inspect metadata and policy or subscribe to upcoming
events from the same radio.

```sh
radioctl capabilities --device /dev/ttyACM0
radioctl tx-policy --device /dev/ttyACM0
radioctl subscribe --device /dev/ttyACM0
```

`subscribe` streams packet and event JSON Lines. It can also write them
with `--log FILE`. Use `--once`, `--seconds`, or a hex `--prefix`
to bound or filter reception. A subscriber receives events from future
traffic and consumes its own queue. Firmware observations, host totals,
and raw packet delivery remain separate. The counters are per radio and
per connection generation, including packets successfully read by the
daemon. They remain available as CLI observer connections come and go.

A control connection owns a lease on its selected radio and any declared
shared resource. Read-only requests remain available through other clients.
The lease covers configuration and operation sequences, including the
gaps between scan visits. A second controller receives a busy error.
Closing the controlling client cancels the receive work it owns, where
firmware supports cancellation. Unrelated operations and other devices
continue. An already accepted TX finishes under firmware control. After
USB loss the daemon invalidates attached sessions and retries the device
path. Reconnect clients to the new generation. Start RX or scan explicitly
once the device is back.

Use direct mode for raw serial capture and for firmware experiments that
need their own wire negotiation. Stop the daemon first if it owns that
device. The daemon supports the standard operations used by the CLI.
Vendor-specific operations can use a direct session. Scan scheduling
runs in the client, and the daemon arbitrates its acquisitions.

## Optional user service

The Debian package includes a user unit. To select stable paths, set
`RADIOCTLD_ARGS` in `~/.config/radioctl/daemon.env`. For example:

```ini
RADIOCTLD_ARGS="--device /dev/serial/by-path/your-usb-radio"
```

Start it for the current user with `systemctl --user start radioctld.service`
or enable it at login with `systemctl --user enable --now radioctld.service`.
Without an environment file it manages `/dev/ttyACM0`. The service inherits
your access to the serial devices.

## Debian builds

Run `tools/build-deb.sh` from the checkout to produce the core package
and optional adapter packages in `build/debian/`. Pass an alternate
output directory as the first argument. The build uses pip, setuptools,
wheel and dpkg-deb. It builds a local wheel without fetching or installing
Python packages. The core package includes the daemon entry point and
optional user unit.

The [Debian workflow](../.github/workflows/debian.yml) builds and tests both
packages on version tags and manual runs. Its `radioctl-debs` artifact
contains the release binaries for attachment to the GitHub release.

To add another optional package, create a directory for it under
`packaging/debian/adapters/`. The directory name is the Debian package
name. Its `control` file defines dependencies and the description. Its
`install` file maps one checkout-relative source file per line to a
destination relative to the filesystem root. The builder supplies the
shared version and metadata and stages each package separately.

## IPC and transport boundary

The socket defaults to `$XDG_RUNTIME_DIR/radioctl/control.sock` or
`~/.cache/radioctl/control.sock`. Its directory must be owned by the
daemon user with mode 0700 and the socket is mode 0600. The server also
checks Linux `SO_PEERCRED` and requires the same UID. Observational access
is an enforced mode on the connection. The UID boundary protects both
packet data and state-changing access. Firmware arming, payload limits,
hardware interlocks, and timing and airtime restrictions still govern TX.

IPC v1 uses UTF-8 JSON objects separated by LF, bounded to 300,000 bytes
per line. A request has a positive integer `id`, `v: 1`, a `method`
name and a `params` object. Replies echo `id` and contain `result`
or `error`. An attached client issues one request at a time.
Events use `{"event": ...}` with no request ID and can arrive between
replies. A bounded outbound queue and separate socket writer per client
keep a blocked subscriber out of the firmware worker. A subscriber that
overflows its queue is disconnected and can reconnect.

| Method | Parameters and result |
| --- | --- |
| `devices`, `stop` | Empty parameters on an unattached management connection. List device sessions or stop this daemon. |
| `attach` | `device` path and boolean `readonly`. Return identity, ABI, firmware version, and descriptor bytes in hex. Bind this connection to the current device generation. |
| `claim` | `radio` index. Reserve control until the connection closes. State-changing requests also claim automatically. |
| `request` | `radio`, numeric host ABI `op`, and hex `body`. Return the successful reply body in hex and an IPC `token` for asynchronous operations. Firmware rejections preserve their result code and detail bytes. |
| `cancel` | `radio` and IPC `token`. Request cancellation of an operation owned by this connection. |
| `subscribe` | `radio` index. Receive future events for the selected radio in addition to any owned operation events. |
| `stats` | `radio` and boolean `fresh`. Return generation, cache counters, provenance and optional firmware STATUS. |

The daemon translates each accepted operation into a firmware token and
correlates its replies and events on the owning `Session`. IPC operation
tokens are independent of firmware token reuse. Packet events include
the configuration used during reception when known. Payload bytes are hex,
and vendor metadata bytes are represented as a `hex` object. Unexpected
wire responses or a disconnect invalidate that firmware session instead
of replaying requests against a newly opened port.

Applications can use [the Python API](radioctl-user-api.md) with
`DaemonSession` from `radioctl.daemon_client`. The session supplies the
same `Radio` operations and typed events. Use its `subscribe(index)` and
`statistics(index, fresh=False)` methods for daemon-only functions. An
alternative device backend plugs in at the daemon's framed-transport
opener. The CLI does not require PHY-specific code for the daemon.
