#!/usr/bin/env bash
# Make I2S0 (pins 12, 35, 38, 40) a normal sound card. Run on the Orange Pi, then reboot.
#
# Usage: sudo i2s/install.sh [--uninstall]

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

NAME=adlerauge-i2s0
ENV_FILE=/boot/orangepiEnv.txt
DTBO=/boot/overlay-user/$NAME.dtbo
PULSE=/etc/pulse/default.pa.d/adlerauge-i2s.pa
RULES=/etc/udev/rules.d/90-adlerauge-i2s.rules
DEFAULT_PA=/etc/pulse/default.pa

die() { echo "error: $*" >&2; exit 1; }
[[ $EUID -eq 0 ]] || die "run it with sudo"
[[ -f $ENV_FILE ]] || die "$ENV_FILE not found: this is not an Orange Pi"

# Rewrite the user_overlays= line without (and, for "add", again with) our overlay.
# Goes through a temporary file, so a power cut never leaves half a boot config.
set_overlay() {
    local list
    list=$(sed -n 's/^user_overlays=//p' "$ENV_FILE" | tr ' ' '\n' | grep -vx "$NAME" | xargs || true)
    [[ $1 == add ]] && list=$(xargs <<<"$list $NAME")
    { sed -e '/^user_overlays=/d' -e '$a\' "$ENV_FILE"
      if [[ -n $list ]]; then echo "user_overlays=$list"; fi
    } > "$ENV_FILE.new"
    sync "$ENV_FILE.new"
    mv "$ENV_FILE.new" "$ENV_FILE"
    sync
}

if [[ ${1:-} == --uninstall ]]; then
    set_overlay remove
    rm -f "$DTBO" "$PULSE" "$RULES"
    echo "Removed. Reboot to finish."
    exit 0
fi
[[ $# -eq 0 ]] || die "unknown option: $1"

mkdir -p /boot/overlay-user /etc/pulse/default.pa.d
dtc -q -@ -I dts -O dtb -o "$DTBO" "$NAME.dts"
[[ -e $ENV_FILE.bak-before-i2s ]] || cp -p "$ENV_FILE" "$ENV_FILE.bak-before-i2s"
set_overlay add
install -m 644 adlerauge-i2s.pa "$PULSE"
install -m 644 90-adlerauge-i2s.rules "$RULES"

# The image opens the cards by number, which can change when a card is added.
[[ -e $DEFAULT_PA.bak-before-i2s ]] || cp -p "$DEFAULT_PA" "$DEFAULT_PA.bak-before-i2s"
sed -i -e '/sink_name=HDMI-Playback/s/device=hw:0,0/device=hw:allwinnerhdmi,0/' \
       -e '/^load-module.*device=hw:1,0 sink_name=AudioCodec-Playback/s/^/#/' "$DEFAULT_PA"

echo "Installed. Reboot, then test: .venv/bin/python src/play_song.py"
