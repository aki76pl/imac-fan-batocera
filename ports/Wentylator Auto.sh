#!/bin/sh
# Batocera Ports entry: iMac fan preset "auto" (factory SMC).
exec python3 /userdata/system/imacfan/imacfan.py preset auto >>/userdata/system/logs/imacfan.log 2>&1
