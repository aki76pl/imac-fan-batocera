# imacfan: fan control for Intel iMacs on Batocera

Version 0.4.3 (see [CHANGELOG.md](CHANGELOG.md)). Small fan-speed tool for Intel iMacs without a T2 chip (built for the iMac 2019 i7)
running Batocera Linux. It works through the kernel `applesmc` driver
(`/sys/devices/platform/applesmc.768/fan*_*`). It uses Python 3 standard library only and does not
depend on a particular Batocera version.

## How it works

The daemon reads the temperatures every 2 s, maps the hottest one onto a curve and **raises the fan
minimum** (`fanN_min`). The SMC stays in automatic mode, so it can still spin the fan faster on its
own.

Safety rules:

- The fan is never set below its factory minimum or above its maximum.
- The factory minimum is recorded once in `factory.json`, before anything is changed, so a crash
  cannot make the tool forget it.
- On stop, SIGTERM, Ctrl+C or a crash, the factory minimum is written back and manual mode is
  switched off.
- If no temperature can be read, the fan goes to maximum (fail-safe).
- At 95 °C or more on any sensor, the fan goes to maximum regardless of the preset.
- Speed goes up immediately but comes down by at most 100 rpm per step.

If the process is killed with SIGKILL, the service script runs `imacfan auto` afterwards. If even
that is skipped, the worst case is a fan that stays faster than needed until the next reboot.

## Install

Copy the folder to the iMac (for example to `/userdata/system/imacfan-src`), then over SSH:

```sh
cd /userdata/system/imacfan-src
sh install.sh            # copy files, service stays OFF, prints the read-only probe
sh install.sh --enable   # enable at boot (batocera-services) and start
```

The installer backs up every file it overwrites to `/userdata/system/imacfan-backup/<date>/` and
never overwrites an existing `config.json`. To remove everything: `sh uninstall.sh`.

Installed files:

| Path | What |
|---|---|
| `/userdata/system/imacfan/imacfan.py` | the tool |
| `/userdata/system/services/imacfan` | Batocera service (start/stop/restart/reload/status) |
| `/userdata/system/configs/imacfan/config.json` | settings and presets |
| `/userdata/system/configs/imacfan/factory.json` | recorded factory minimums |
| `/userdata/system/imacfan/imacfan_menu.py` | fullscreen settings screen |
| `/userdata/system/imacfan/hud.sh` | one HUD line: fan rpm and mode |
| `/userdata/roms/ports/Wentylator *.sh` | Ports entries: Ustawienia (settings screen), Auto, Cicho, Normalnie, Max |
| `/userdata/system/logs/imacfan.log` | log |

## Commands

```sh
python3 /userdata/system/imacfan/imacfan.py probe         # read-only hardware report
python3 /userdata/system/imacfan/imacfan.py status        # rpm, min/max, temperatures, daemon
python3 /userdata/system/imacfan/imacfan.py set 1800      # raise the minimum to 1800 rpm (one-shot)
python3 /userdata/system/imacfan/imacfan.py auto          # give control back to the SMC
python3 /userdata/system/imacfan/imacfan.py preset cicho  # switch preset (reloads the daemon)
python3 /userdata/system/imacfan/imacfan.py fixed 60      # constant speed, 0 = factory min, 100 = max
python3 /userdata/system/imacfan/imacfan.py hud on        # in-game HUD with fan speed (see below)
python3 /userdata/system/imacfan/imacfan.py run --dry-run # control loop that only logs, writes nothing
```

`set` and `auto` are overridden by the daemon while it runs. Stop it first:
`/userdata/system/services/imacfan stop`.

## Settings screen (from Batocera)

EmulationStation has no way to add items to its own settings menu, so the settings screen is a
Ports entry: **Ports > Wentylator Ustawienia**. It is a fullscreen pygame window (same display setup
as the G'AIM'E calibration screen) driven by pad or keyboard:

- up/down: choose a row, A / Enter / Start: apply, B / Esc / Select: back to EmulationStation;
- rows: Auto (factory SMC), Cicho, Normalnie, Maksymalnie, any extra presets from `config.json`,
  "Stałe obroty" (constant speed, left/right changes it in 5 % steps), Zamknij;
- the right side shows live fan speed with current/factory minimum and maximum, a CPU block
  (package temperature, load over all threads, clock, physical cores / threads, hottest core) and a
  GPU block (edge temperature, load, core clock, VRAM); the active preset is marked with `*`;
- the screen closes by itself after 5 minutes without input.

![Settings screen preview (fake data)](docs/menu-preview.png)

`coretemp` has one sensor per physical core, so a 6-core / 12-thread i7-8700 shows 6 core
temperatures; the thread count is shown next to the core count.

The bar shows the current speed against the maximum; the yellow mark is the minimum set now and the
grey mark the factory minimum.

Pads with an SDL mapping use the standard layout; other joysticks use the D-pad or left stick,
button 0 to apply and button 1 to go back. With the service enabled, it is also listed under
Main menu > System settings > Services (on/off only) on Batocera versions that have that menu.

## In-game HUD with fan speed

Batocera's in-game HUD is MangoHud. `imacfan hud on` (or the "HUD w grach z obrotami" row on the
settings screen) sets `global.hud=custom` and a `global.hud_custom` layout in
`/userdata/system/batocera.conf`: FPS, frame time, GPU load/temperature/clock, CPU
load/temperature/clock, RAM, and a line `Wentylator  1640 obr./min | Normalnie`. That line comes from
`hud.sh` (MangoHud `exec=`), which reads the fan speed from the SMC and the mode the daemon writes
to `/var/run/imacfan.hud`. The HUD position follows Batocera's own HUD corner setting.

- A copy of `batocera.conf` is saved to `/userdata/system/imacfan-backup/<date>/` first, and the
  previous `global.hud` / `global.hud_custom` values go to `configs/imacfan/hud-backup.json`.
- `imacfan hud off` puts those values back exactly (it changes nothing if the HUD was changed
  since). `uninstall.sh` runs it too. `install.sh` never turns the HUD on by itself.
- It takes effect at the next game start, in emulators where Batocera supports the HUD (x86,
  OpenGL/Vulkan). Polish letters are loaded with MangoHud's `font_glyph_ranges=latin_ext_a`.
- If the system has DejaVu Sans (`/usr/share/fonts/.../DejaVuSans.ttf`), `hud on` sets it as
  `font_file_text`, the font for the text lines (game name, fan line); numbers and graphs keep
  MangoHud's own font. MangoHud cannot fall back per letter, so without DejaVu the built-in font
  is used for everything. Run `hud on` again after a Batocera update to pick up a font change.
- `hud on` also updates a HUD set by an older imacfan version; `hud off` recognises it too.

## Configuration

`config.json` holds only the keys you want to change; anything missing uses the defaults built into
`imacfan.py`. After editing run `/userdata/system/services/imacfan reload`.

| Key | Default | Meaning |
|---|---|---|
| `active_preset` | `normalnie` | preset in use |
| `interval_s` | `2.0` | seconds between steps |
| `smoothing_samples` | `3` | average of the last N readings drives the curve |
| `ramp_down_rpm_per_step` | `100` | how fast the fan may slow down |
| `min_change_rpm` | `50` | smaller changes are not written |
| `emergency_temp_c` | `95` | above this: maximum speed |
| `method` | `min` | `min` = raise `fanN_min` (SMC stays in charge); `manual` = `fanN_manual=1` + `fanN_output` |
| `sensors` | coretemp (all), amdgpu `edge` | `{"hwmon": name, "labels": [...]}` or `{"smc": "TC0P"}` |
| `factory_min_override` | `{}` | e.g. `{"1": 1200}` if the recorded value is wrong |
| `presets` | see below | |

Preset modes: `auto` (factory SMC behaviour), `max`, `fixed` with `percent` (the settings screen
and `imacfan fixed` store theirs as preset `stale`), and `curve` with
points `[temperature °C, percent]`. 0 % is the factory minimum and 100 % is the fan maximum.

```json
"cicho":     {"mode": "curve", "curve": [[60, 0], [72, 15], [82, 40], [90, 75], [95, 100]]},
"normalnie": {"mode": "curve", "curve": [[55, 0], [65, 15], [75, 40], [83, 70], [90, 100]]}
```

The curves follow typical iMac 2019 i7 temperatures under Batocera: idle 35–50 °C, light
emulation 45–60 °C (fan stays at the factory minimum), heavier emulation 60–80 °C (gradual ramp),
full all-core load 85–100 °C (the CPU throttles at 100 °C). Apple's own SMC curve keeps the fan at
minimum until about 80–90 °C. Percent / rpm by temperature, assuming 1200–2700 rpm (the real range
comes from the fan):

| Preset | 50 °C | 60 °C | 65 °C | 70 °C | 75 °C | 80 °C | 85 °C | 90 °C | 95 °C |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| cicho | 0% / 1200 | 0% / 1200 | 6% / 1294 | 12% / 1388 | 22% / 1538 | 35% / 1725 | 53% / 1997 | 75% / 2325 | 100% / 2700 |
| normalnie | 0% / 1200 | 8% / 1312 | 15% / 1425 | 28% / 1612 | 40% / 1800 | 59% / 2081 | 79% / 2379 | 100% / 2700 | 100% / 2700 |

Above 95 °C on any sensor the fan always runs at maximum. Tune the curves after measuring your
own games with `imacfan status`.

The AMD GPU `junction` sensor is left out on purpose: it runs 15–25 °C above `edge` and would keep
the fan loud.

## Tests

Offline tests against a fake sysfs tree (`IMACFAN_ROOT` points every path elsewhere):

```sh
python tests/test_imacfan.py
```

## License

MIT, see [LICENSE](LICENSE).
