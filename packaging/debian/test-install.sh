#!/bin/sh
set -eu

# Run in a disposable Debian environment after apt-get update.
initial_core=$1 initial_adapter=$2 upgrade_core=$3 upgrade_adapter=$4
for package in radioctl radioctl-reticulum; do
    if dpkg-query -W "$package" >/dev/null 2>&1; then
        printf 'This test needs a fresh Debian environment without %s.\n' "$package" >&2
        exit 1
    fi
done

export DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1
apt-get install -y --no-install-recommends "$initial_core"
/usr/bin/radioctl --version
test "$(dpkg-deb -f "$initial_core" Depends)" = 'python3 (>= 3.10)'
test ! -e /usr/share/radioctl/adapters
/usr/bin/python3 -c 'import importlib.util; assert importlib.util.find_spec("RNS") is None'

apt-get install -y --no-install-recommends "$initial_adapter"
adapter=/usr/share/radioctl/adapters/reticulum/RadioctlInterface.py
docs=/usr/share/doc/radioctl-reticulum
test -r "$adapter"
test -r "$docs/README.md"
test -r "$docs/examples/reticulum-lab.json"
test "$(dpkg-deb -f "$initial_adapter" Architecture)" = all

lab=$(mktemp -d)
trap 'rm -rf -- "$lab"' EXIT
mkdir "$lab/interfaces"
ln -sT "$adapter" "$lab/interfaces/RadioctlInterface.py"
cp "$docs/examples/reticulum-config.example" "$lab/config"
printf '\n# Local settings\n' >> "$lab/config"
cp "$lab/config" "$lab/expected"

/usr/bin/python3 - "$lab" <<'PY'
import configparser
import importlib.util
from pathlib import Path
import sys

lab = Path(sys.argv[1])
script = lab / "interfaces/RadioctlInterface.py"
compile(script.read_bytes(), str(script), "exec")
assert importlib.util.find_spec("RNS") is None
config = configparser.ConfigParser()
config.read(lab / "config")
assert not config["[Radioctl lab]"].getboolean("allow_tx")
assert not config["[Radioctl lab]"].getboolean("outgoing")
PY

apt-get install -y --no-install-recommends "$upgrade_core" "$upgrade_adapter"
test "$(dpkg-query -W -f='${Version}' radioctl)" = "$(dpkg-deb -f "$upgrade_core" Version)"
test "$(dpkg-query -W -f='${Version}' radioctl-reticulum)" = "$(dpkg-deb -f "$upgrade_adapter" Version)"
cmp "$lab/expected" "$lab/config"
test -r "$lab/interfaces/RadioctlInterface.py"

apt-get purge -y radioctl-reticulum
test ! -e "$adapter"
test ! -e "$docs"
test -L "$lab/interfaces/RadioctlInterface.py"
cmp "$lab/expected" "$lab/config"
/usr/bin/radioctl --version
apt-get purge -y radioctl
