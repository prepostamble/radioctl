#!/usr/bin/env bash
set -euo pipefail

source_root=$(cd -- "$(dirname -- "$0")/.." && pwd)
output_dir=$(realpath -m -- "${1:-build/debian}")
work_dir=$(mktemp -d "${TMPDIR:-/tmp}/radioctl-deb.XXXXXX")
trap 'rm -rf -- "$work_dir"' EXIT

stage="$work_dir/package"
dist="$stage/usr/lib/python3/dist-packages"
docs="$stage/usr/share/doc/radioctl"
mkdir -p "$output_dir" "$work_dir/source" "$dist" "$docs" "$stage/DEBIAN"
cp -R -- "$source_root/pyproject.toml" "$source_root/README.md" "$source_root/LICENSE" \
    "$source_root/radioctl" "$work_dir/source/"
export SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-$(git -C "$source_root" show -s --format=%ct)}
python3 -m pip --disable-pip-version-check --no-cache-dir wheel --no-deps \
    --no-build-isolation --no-index --wheel-dir "$work_dir" "$work_dir/source"

version=$(
    python3 - "$work_dir" "$dist" "$stage/usr/bin" <<'PY'
import configparser
from email.parser import BytesParser
from pathlib import Path
import sys
import zipfile

work, dist, bin_dir = map(Path, sys.argv[1:])
wheel, = work.glob("radioctl-*.whl")
with zipfile.ZipFile(wheel) as archive:
    archive.extractall(dist)
metadata, = dist.glob("radioctl-*.dist-info")
print(BytesParser().parsebytes((metadata / "METADATA").read_bytes())["Version"])
entry_points = configparser.ConfigParser(interpolation=None)
entry_points.read(metadata / "entry_points.txt")
bin_dir.mkdir()
for name, entry_point in entry_points["console_scripts"].items():
    module, function = entry_point.split(":")
    wrapper = bin_dir / name
    wrapper.write_text(
        f"#!/usr/bin/python3\nfrom {module} import {function}\n\n"
        f"if __name__ == \"__main__\":\n    raise SystemExit({function}())\n"
    )
    wrapper.chmod(0o755)
PY
)
package_version="$version-${DEB_REVISION:-1}"
dpkg --validate-version "$package_version"
maintainer=$(git -C "$source_root" show -s --format='%an <%ae>')
revision=$(git -C "$source_root" rev-parse HEAD)
if test -n "$(git -C "$source_root" status --porcelain)"; then
    revision="$revision with working-tree changes"
fi

cp -R -- "$source_root/docs" "$source_root/examples" "$docs/"
install -m644 "$source_root/LICENSE" "$docs/copyright"
install -Dm644 "$source_root/tools/radioctl.bash" "$stage/usr/share/bash-completion/completions/radioctl"
install -Dm644 "$source_root/packaging/systemd/radioctld.service" "$stage/usr/lib/systemd/user/radioctld.service"
cat > "$stage/DEBIAN/control" <<CONTROL
Package: radioctl
Version: $package_version
Section: hamradio
Priority: optional
Architecture: all
Depends: python3 (>= 3.10)
Installed-Size: $(du -sk "$stage/usr" | cut -f1)
Maintainer: $maintainer
Homepage: https://github.com/prepostamble/radioctl
Description: Linux packet-radio command line tools and library
 Discover and configure radios, receive packets, scan channels and use
 advertised transmit commands. Includes the optional radioctld userspace
 daemon, a capability descriptor compiler and a virtual radio simulator.
CONTROL
cat > "$docs/changelog.Debian" <<CHANGELOG
radioctl ($package_version) unstable; urgency=medium

  * Build the userspace package from revision $revision.

 -- $maintainer  $(LC_ALL=C.UTF-8 date -R -d "@$SOURCE_DATE_EPOCH")
CHANGELOG
gzip -n -9 "$docs/changelog.Debian"
find "$stage" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
dpkg-deb --root-owner-group --build "$stage" "$output_dir/radioctl_${package_version}_all.deb"
