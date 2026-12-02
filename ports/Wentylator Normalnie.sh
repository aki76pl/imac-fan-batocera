#!/bin/sh
# Batocera Ports entry: iMac fan preset "normalnie" (normal curve).
exec python3 /userdata/system/imacfan/imacfan.py preset normalnie >>/userdata/system/logs/imacfan.log 2>&1
