#!/bin/sh
set -eu
umask 022
cd "$(dirname "$0")"
version=1.0.0
package=displaylink-monitor-control
output="$PWD/dist"
mkdir -p "$output"
stage=$(mktemp -d "$output/.build.XXXXXX")
trap 'rm -r -- "$stage"' EXIT
chmod 755 "$stage"
install -d "$stage/DEBIAN" "$stage/usr/lib/$package" "$stage/usr/bin" \
  "$stage/usr/share/applications" "$stage/usr/lib/udev/rules.d" "$stage/usr/share/doc/$package"
cat > "$stage/DEBIAN/control" <<EOF
Package: $package
Version: $version
Architecture: all
Maintainer: FelipeDanielH <26679582+FelipeDanielH@users.noreply.github.com>
Depends: python3 (>= 3.10), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1 (>= 1.4), udev
Section: utils
Priority: optional
Description: Physical DDC/CI monitor controls for GNOME
 Control brightness and contrast for validated StarTech DisplayLink
 and Philips HDMI monitors with a GNOME-synchronized display map.
EOF
for file in monitor.py control.py layout.py monitores.py; do
  install -m 644 "$file" "$stage/usr/lib/$package/$file"
done
cat > "$stage/usr/bin/$package" <<'EOF'
#!/bin/sh
exec /usr/bin/python3 -IB /usr/lib/displaylink-monitor-control/monitores.py "$@"
EOF
chmod 755 "$stage/usr/bin/$package"
install -m 644 local.startech.Monitores.desktop "$stage/usr/share/applications/"
install -m 644 70-startech-evdi-ddc.rules "$stage/usr/lib/udev/rules.d/"
install -m 644 README.md "$stage/usr/share/doc/$package/"
if [ -f LICENSE ]; then install -m 644 LICENSE "$stage/usr/share/doc/$package/copyright"; fi
cat > "$stage/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = configure ] && [ -d /run/udev ]; then
  udevadm control --reload-rules
  udevadm trigger --settle --action=change --subsystem-match=i2c-dev --attr-match='name=DisplayLink I2C Adapter'
fi
EOF
cat > "$stage/DEBIAN/postrm" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = remove ] && [ -d /run/udev ]; then
  udevadm control --reload-rules
fi
EOF
chmod 755 "$stage/DEBIAN/postinst" "$stage/DEBIAN/postrm"
# Reproducible timestamps and ownership. No install or sudo during build.
export SOURCE_DATE_EPOCH=1797638400
dpkg-deb --root-owner-group --build "$stage" "$output/${package}_${version}_all.deb"
cd "$output"
sha256sum "${package}_${version}_all.deb" > SHA256SUMS
