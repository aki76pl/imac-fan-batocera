# Changelog

## 0.4.3 (2026-12-04)

- HUD: DejaVu Sans as the font for text lines (`font_file_text`) when the system has it;
  otherwise MangoHud's built-in font as before.

## 0.4.2 (2026-12-04)

- HUD state file and `batocera.conf` edits always use UTF-8 (meant for 0.4.1, missed there),
  so Polish letters do not depend on the system locale.

## 0.4.1 (2026-12-04)

- HUD: Polish letters (`font_glyph_ranges=latin_ext_a`), "obr./min", "Stałe 40%",
  "AWARIA CZUJNIKÓW – max".
- `hud on` updates and `hud off` removes a HUD set by an older version.

## 0.4.0 (2026-12-04)

- In-game HUD with fan speed: `imacfan hud on|off|status` and a row on the settings screen. Uses
  Batocera's MangoHud HUD (`global.hud=custom`, `global.hud_custom`) with a fan line from `hud.sh`;
  backs up `batocera.conf` and restores the previous HUD settings on `off`.
- The daemon writes the active mode to `/var/run/imacfan.hud` for the HUD.

## 0.3.1 (2026-12-04)

- GPU core clock shown in GHz (e.g. 1.34 GHz), like the CPU.

## 0.3.0 (2026-12-04)

- Settings screen and `imacfan status`: CPU block (temperature, load over all threads, clock,
  physical cores / threads, hottest core) and GPU block (temperature, load, clock, VRAM).
  Explains why only 6 core temperatures appear on a 6-core / 12-thread CPU.

## 0.2.3 (2026-12-03)

- Curves tuned to typical iMac 2019 i7 temperatures: light emulation stays at the factory
  minimum, heavier emulation ramps gradually. normalnie [[55, 0], [65, 15], [75, 40], [83, 70], [90, 100]], cicho [[60, 0], [72, 15], [82, 40], [90, 75], [95, 100]].
  An existing `config.json` with its own presets keeps them.

## 0.2.2 (2026-12-02)

- MIT license (LICENSE).

## 0.2.1 (2026-12-02)

- Settings screen: status panel with name/value columns, speed bar with current and factory
  minimum marks, readable sensor names (CPU, GPU), °C, warnings in colour; preview in README.

## 0.2.0 (2026-12-02)

- Fullscreen settings screen (`imacfan_menu.py`, Ports > "Wentylator Ustawienia"): live fan speed
  and temperatures, preset choice, constant speed in 5 % steps, pad or keyboard.
- New command `imacfan fixed <percent>` (stored as preset `stale`).

## 0.1.0 (2026-12-02)

- First version: CLI (probe, status, set, auto, preset, run), Batocera service, temperature curve
  presets, Ports presets, install/uninstall with backups, offline tests.
- Not yet tried on real hardware.
