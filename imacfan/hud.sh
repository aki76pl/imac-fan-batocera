#!/bin/sh
# One line for the in-game HUD (MangoHud exec=): fan speed from the SMC and the imacfan mode.
# Runs every HUD refresh, so it must stay cheap: no python, only cat.
SMC=/sys/devices/platform/applesmc.768
rpm=""
for f in "$SMC"/fan*_input; do
    [ -r "$f" ] || continue
    v=$(cat "$f" 2>/dev/null)
    rpm="${rpm:+$rpm/}${v:-?}"
done
mode=$(cat /var/run/imacfan.hud 2>/dev/null)
echo "${rpm:-?} obr./min | ${mode:-SMC auto}"
