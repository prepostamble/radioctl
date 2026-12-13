# Reticulum and MeshChat over radioctl

This experimental Reticulum interface carries datagrams between matching
adapters using radios managed by `radioctld`. It requires radioctl 0.1.2 or
newer and Python 3.10 or newer. The adapter is a separate Reticulum module.

Both endpoints need the same radio profile, four-digit hexadecimal `network`
value and `frame_bytes`. Choose a stable device path for each endpoint.
The adapter's framing is specific to this link. Stock RNode and MeshCore
nodes use different framing.

## Install the Debian packages

Download both Debian packages from the same build. Run APT from the
directory containing them, using the filenames from that build.

```sh
sudo apt install ./radioctl_0.1.2-1_all.deb ./radioctl-reticulum_0.1.2-1_all.deb
```

The Debian adapter package installs the module under
`/usr/share/radioctl/adapters/reticulum/` and examples under
`/usr/share/doc/radioctl-reticulum/examples/`. It does not install Reticulum
or create any user configuration. Debian Bookworm and Trixie do not ship
Reticulum in their main archives. Use your existing Reticulum Python
environment or create one explicitly as shown below.

Set up a separate receive-only test configuration. The link and copies
refuse to replace existing files. Keep the symlink to pick up adapter
updates when APT upgrades the package.

```sh
lab_dir="$HOME/.config/reticulum-radioctl"
examples_dir=/usr/share/doc/radioctl-reticulum/examples
mkdir -p "$lab_dir/interfaces" "$HOME/.config/radioctl"
ln -sT /usr/share/radioctl/adapters/reticulum/RadioctlInterface.py \
  "$lab_dir/interfaces/RadioctlInterface.py"
cp -n "$examples_dir/reticulum-config.example" "$lab_dir/config"
cp -n "$examples_dir/reticulum-lab.json" "$HOME/.config/radioctl/"
```

If you already configured a Reticulum instance, add the sample interface
block to its existing `[interfaces]` section and link the module in that
instance's `interfaces/` directory. Reticulum loads interfaces from the
configuration directory used by the process running the stack.

## Install from source

Run the following from the radioctl source checkout on each host. This
creates a separate receive-only Reticulum configuration for the test.

```sh
lab_dir="$HOME/.config/reticulum-radioctl"
mkdir -p "$lab_dir/interfaces" "$HOME/.config/radioctl"
cp -i adapters/reticulum/RadioctlInterface.py "$lab_dir/interfaces/"
cp -i adapters/reticulum/reticulum-config.example "$lab_dir/config"
cp -i adapters/reticulum/reticulum-lab.json "$HOME/.config/radioctl/"
```

## Configure the daemon and radio

```sh
systemctl --user start radioctld
radioctl daemon status
radioctl list
```

Set `device` in `$lab_dir/config` to the managed device path.
Adjust the JSON profile to match the required PHY on both radios and
check it with the actual device path.

```sh
radioctl config validate --device /dev/ttyACM0 --profile "$HOME/.config/radioctl/reticulum-lab.json"
radioctl capabilities --device /dev/ttyACM0
```

## Run standalone Reticulum

If you need a new Reticulum environment on Debian, create a dedicated
virtual environment using the Debian interpreter. Install the Python
package `rns` into that environment as your normal user. The
`--system-site-packages` flag lets that environment import APT's radioctl.

```sh
sudo apt install python3-venv
rns_env="$HOME/.local/share/reticulum-radioctl/venv"
/usr/bin/python3 -m venv --system-site-packages "$rns_env"
"$rns_env/bin/python" -m pip install rns
"$rns_env/bin/python" -c 'import RNS, radioctl.daemon_client'
"$rns_env/bin/rnsd" --config "$HOME/.config/reticulum-radioctl"
```

## Run MeshChat

Use a source installation of
[Reticulum MeshChat](https://github.com/liamcottle/reticulum-meshchat).
Keep the Reticulum version specified by your MeshChat release. For a new
MeshChat environment with the Debian radioctl package, create its virtual
environment with `/usr/bin/python3 -m venv --system-site-packages` before
following MeshChat's dependency and frontend setup. For an existing
isolated virtual environment, you can install the matching radioctl source
checkout with `python -m pip install /path/to/radioctl` using that
environment's Python. Bundled MeshChat applications use their own Python
runtime and may not see APT's radioctl.

```sh
python -c 'import RNS, radioctl.daemon_client'
python meshchat.py --reticulum-config-dir "$HOME/.config/reticulum-radioctl" \
  --storage-dir "$HOME/.local/share/meshchat-radioctl"
```

## Confirm reception setup

Reticulum should log `RadioctlInterface[Radioctl lab]: Ready (receive-only)`.
The adapter owns the daemon's radio lease while active. In another terminal,
`radioctl stats --device /dev/ttyACM0` and `radioctl subscribe --device /dev/ttyACM0`
can observe it. Stop any competing RX or scan session before starting the
adapter. Restart Reticulum if the daemon connection or radio is lost.

APT upgrades preserve your local configuration. If you remove
`radioctl-reticulum`, disable the custom interface in your Reticulum config
and remove the symlink you created. APT leaves your profile and config in
place.

## Enable a two-radio test

Check the TX settings and policy on both devices before enabling the link.
The example PHY is a starting point for radios that advertise those settings.
Use a profile permitted by each device and follow the hardware supplier's
[RF operating requirements](https://github.com/prepostamble/radioctl/blob/main/docs/radioctl-safety.md).

```sh
radioctl tx-policy --device /dev/ttyACM0 --length 32
```

On each endpoint, with MeshChat stopped, explicitly set both `outgoing = yes`
and `allow_tx = yes`. If the firmware requires arming, use the existing
[radioctl TX procedure](https://github.com/prepostamble/radioctl#send-a-test-packet). The adapter
never arms the radio. On restart, Reticulum can send announces and other
protocol traffic as well as messages. Announce each endpoint from MeshChat,
then try a short message once both peers are visible.

## Packet budget and behaviour

- Each RF fragment carries a 12-byte header with a magic and version,
  link identifier, random datagram identifier, fragment index and count.
  A CRC-32 at the end of the datagram checks reassembly. It provides no
  authentication. Reticulum handles its own packet security and can use
  matching `network_name` and `passphrase` settings for interface access control.
- With a 32-byte RF limit, each fragment carries up to 20 bytes of the
  datagram and checksum. A 500-byte Reticulum packet costs 26 transmissions.
  A 40-second guard would put at least 1,000 seconds between the first and
  last attempt. Reticulum handshakes, delivery retries and announcements
  consume additional airtime and normal MeshChat timeouts may expire.
- `frame_bytes` is a common ceiling across both radios. Increase it only
  if both devices advertise sufficient RX, TX and request sizes and their
  packet formats allow it. The adapter checks these limits at startup.
- `packet_lifetime` is the local queue lifetime and receiver assembly
  lifetime in seconds. Its default is 120. Increase it on both endpoints
  for slow experiments. This does not extend Reticulum protocol timeouts.
  `tx_timeout` defaults to 10 seconds for a firmware completion. Set
  `socket` to use a non-default daemon socket.
- During a firmware deferral the adapter continues receiving. It honors
  reported delays and the advertised quiet interval. It pauses RX only
  when the device requires idle TX and resumes after that operation ends.
  Failed or expired datagrams are dropped. This link uses bounded
  reassembly, best-effort delivery and no link-layer retries or ACKs.

## Test without RF

With Reticulum installed alongside the radioctl checkout, run:

```sh
python -m unittest discover -s adapters/reticulum -p 'test_*.py'
```

The tests use a local daemon with virtual radios. They do not open the
physical serial device or transmit RF.
