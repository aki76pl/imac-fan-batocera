#!/bin/sh
# Batocera Ports entry: iMac fan preset "max" (maximum).
exec python3 /userdata/system/imacfan/imacfan.py preset max >>/userdata/system/logs/imacfan.log 2>&1
