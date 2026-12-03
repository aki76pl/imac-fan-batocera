#!/bin/sh
# Remove imacfan and give fan control back to the SMC. Keeps /userdata/system/configs/imacfan
# and backups in /userdata/system/imacfan-backup.
if [ -x /userdata/system/services/imacfan ]; then
    /userdata/system/services/imacfan stop
fi
command -v batocera-services >/dev/null 2>&1 && batocera-services disable imacfan 2>/dev/null
[ -f /userdata/system/imacfan/imacfan.py ] && python3 /userdata/system/imacfan/imacfan.py hud off
[ -f /userdata/system/imacfan/imacfan.py ] && python3 /userdata/system/imacfan/imacfan.py auto
rm -f /userdata/system/services/imacfan
for p in Auto Cicho Normalnie Max Ustawienia; do rm -f "/userdata/roms/ports/Wentylator $p.sh"; done
rm -rf /userdata/system/imacfan
echo "imacfan removed, SMC automatic control active. Config kept in /userdata/system/configs/imacfan"
