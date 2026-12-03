#!/bin/sh
# Install imacfan into /userdata (survives Batocera updates, no overlay changes).
# Run on Batocera from the repository folder:
#   sh install.sh            copy files, keep the service off, print the read-only probe
#   sh install.sh --enable   also enable the service at boot and start it now
set -e
SRC=$(cd "$(dirname "$0")" && pwd)
APP=/userdata/system/imacfan
CFG=/userdata/system/configs/imacfan
BAK=/userdata/system/imacfan-backup/$(date +%Y%m%d-%H%M%S)

backup() {  # back up a file we are about to overwrite
    if [ -e "$1" ]; then
        mkdir -p "$BAK"
        cp -a "$1" "$BAK/"
        echo "backup: $1 -> $BAK/"
    fi
}

mkdir -p "$APP" "$CFG" /userdata/system/services /userdata/system/logs /userdata/roms/ports

backup "$APP/imacfan.py"
backup "$APP/imacfan_menu.py"
backup "$APP/hud.sh"
cp "$SRC/imacfan/imacfan.py" "$SRC/imacfan/imacfan_menu.py" "$SRC/imacfan/hud.sh" "$APP/"
cp "$SRC/VERSION" "$APP/VERSION"

backup /userdata/system/services/imacfan
cp "$SRC/services/imacfan" /userdata/system/services/imacfan

for f in "$SRC"/ports/*.sh; do
    backup "/userdata/roms/ports/$(basename "$f")"
    cp "$f" /userdata/roms/ports/
done

# Never overwrite the user's config.
if [ ! -f "$CFG/config.json" ]; then
    cp "$SRC/config/config.json" "$CFG/config.json"
    echo "config: $CFG/config.json (new)"
else
    echo "config: $CFG/config.json kept"
fi

chmod +x "$APP/imacfan.py" "$APP/hud.sh" /userdata/system/services/imacfan /userdata/roms/ports/Wentylator*.sh

echo
python3 "$APP/imacfan.py" probe
echo

if [ "$1" = "--enable" ]; then
    if command -v batocera-services >/dev/null 2>&1; then
        batocera-services enable imacfan
    else
        echo "batocera-services not found (older Batocera); start manually: /userdata/system/services/imacfan start"
    fi
    /userdata/system/services/imacfan restart
    sleep 3
    python3 "$APP/imacfan.py" status
    echo "Installed and running. Log: /userdata/system/logs/imacfan.log"
else
    echo "Installed, service NOT enabled. Check the probe above, then: sh install.sh --enable"
fi
