#!/usr/bin/env python3
"""imacfan - fan control for Intel iMacs (no T2) running Batocera Linux.

Talks to the Apple SMC through the Linux `applesmc` driver (sysfs). Python 3 standard library only.

Safety model:
  * Default method "min": only fanN_min is raised. The SMC stays in automatic mode and can still
    spin the fan faster on its own. The fan is never asked to go below its factory minimum.
  * On exit, SIGTERM, SIGINT or an unhandled error the factory minimum is written back and
    manual mode is switched off ("auto").
  * If no temperature can be read, the fan goes to its maximum (fail-safe).

Commands: probe, status, set, auto, preset, run, version. See README.md.
"""

import argparse
import glob
import json
import os
import signal
import subprocess
import sys
import time

VERSION = "0.4.3"

# Every absolute path goes through P() so the tool can be tested against a fake tree.
ROOT = os.environ.get("IMACFAN_ROOT", "")


def P(path):
    return ROOT + path


SMC_PLATFORM_DIR = "/sys/devices/platform/applesmc.768"
HWMON_DIR = "/sys/class/hwmon"
CONFIG_DIR = "/userdata/system/configs/imacfan"
CONFIG_FILE = CONFIG_DIR + "/config.json"
FACTORY_FILE = CONFIG_DIR + "/factory.json"
PIDFILE = "/var/run/imacfan.pid"
SERVICE = "/userdata/system/services/imacfan"
HUD_STATE = "/var/run/imacfan.hud"          # mode text read by hud.sh
HUD_SCRIPT = "/userdata/system/imacfan/hud.sh"
BATOCERA_CONF = "/userdata/system/batocera.conf"
HUD_BACKUP = CONFIG_DIR + "/hud-backup.json"
# MangoHud lines for global.hud_custom (Batocera turns "\\n" into newlines). Batocera adds font size
# and position (hud_corner) itself. font_glyph_ranges=latin_ext_a loads the Polish letters.
HUD_LINES = [
    "font_glyph_ranges=latin_ext_a",
    "background_alpha=0.6",
    "legacy_layout=false",
    "custom_text=%GAMENAME%",
    "custom_text=%EMULATORCORE%",
    "fps",
    "frametime",
    "gpu_stats",
    "gpu_temp",
    "gpu_core_clock",
    "cpu_stats",
    "cpu_temp",
    "cpu_mhz",
    "ram",
    "custom_text=Wentylator",
    "exec=" + HUD_SCRIPT,
]

DEFAULT_CONFIG = {
    "config_version": 1,
    "active_preset": "normalnie",
    "interval_s": 2.0,
    "smoothing_samples": 3,
    "ramp_down_rpm_per_step": 100,
    "min_change_rpm": 50,
    "emergency_temp_c": 95,
    "method": "min",
    "sensors": [
        {"hwmon": "coretemp"},
        {"hwmon": "amdgpu", "labels": ["edge"]},
    ],
    "factory_min_override": {},
    "presets": {
        "auto": {"mode": "auto"},
        "cicho": {"mode": "curve", "curve": [[60, 0], [72, 15], [82, 40], [90, 75], [95, 100]]},
        "normalnie": {"mode": "curve", "curve": [[55, 0], [65, 15], [75, 40], [83, 70], [90, 100]]},
        "max": {"mode": "max"},
    },
}


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


# ---------------------------------------------------------------- sysfs helpers

def read_text(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


def read_int(path):
    s = read_text(path)
    try:
        return int(s)
    except (TypeError, ValueError):
        return None


def write_int(path, value):
    with open(path, "w") as f:
        f.write("%d\n" % int(value))


# ---------------------------------------------------------------- SMC

def find_smc_dir(try_modprobe=False):
    d = P(SMC_PLATFORM_DIR)
    if os.path.isfile(os.path.join(d, "fan1_input")):
        return d
    # Some kernels put the attributes under the hwmon device instead.
    for name_file in glob.glob(P(HWMON_DIR) + "/hwmon*/name"):
        if read_text(name_file) == "applesmc":
            base = os.path.dirname(name_file)
            for cand in (base, os.path.join(base, "device")):
                if os.path.isfile(os.path.join(cand, "fan1_input")):
                    return cand
    if try_modprobe and not ROOT:
        subprocess.call(["modprobe", "applesmc"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1)
        return find_smc_dir(False)
    return None


class Fan:
    def __init__(self, smc_dir, n):
        self.n = n
        self.base = os.path.join(smc_dir, "fan%d_" % n)

    def f(self, attr):
        return self.base + attr

    def has(self, attr):
        return os.path.exists(self.f(attr))

    def get(self, attr):
        return read_int(self.f(attr))

    @property
    def label(self):
        return read_text(self.f("label")) or ("fan%d" % self.n)

    def info(self):
        return {a: self.get(a) for a in ("input", "min", "max", "manual", "output", "safe")}


def list_fans(smc_dir):
    fans = []
    n = 1
    while os.path.isfile(os.path.join(smc_dir, "fan%d_input" % n)):
        fans.append(Fan(smc_dir, n))
        n += 1
    return fans


def smc_temps(smc_dir):
    """applesmc temperatures as {key: celsius}; labels are SMC keys such as TC0P."""
    out = {}
    for inp in sorted(glob.glob(os.path.join(smc_dir, "temp*_input"))):
        v = read_int(inp)
        if v is None:
            continue
        key = read_text(inp[:-len("input")] + "label") or os.path.basename(inp)
        out[key] = v / 1000.0
    return out


# ---------------------------------------------------------------- hwmon temperatures

def hwmon_devices():
    """{hwmon name: [dirs]} for every hwmon device."""
    devs = {}
    for name_file in sorted(glob.glob(P(HWMON_DIR) + "/hwmon*/name")):
        name = read_text(name_file)
        if name:
            devs.setdefault(name, []).append(os.path.dirname(name_file))
    return devs


def hwmon_temps(d):
    out = {}
    for inp in sorted(glob.glob(os.path.join(d, "temp*_input"))):
        v = read_int(inp)
        if v is None:
            continue
        label = read_text(inp[:-len("input")] + "label") or os.path.basename(inp)[:-len("_input")]
        out[label] = v / 1000.0
    return out


def read_sensors(cfg, smc_dir):
    """Returns ({'name/label': celsius}, ok). ok is False when no configured sensor gave a value."""
    devs = hwmon_devices()
    values = {}
    for s in cfg.get("sensors", []):
        labels = s.get("labels")
        if "hwmon" in s:
            for d in devs.get(s["hwmon"], []):
                for label, v in hwmon_temps(d).items():
                    if labels and label not in labels:
                        continue
                    values["%s/%s" % (s["hwmon"], label)] = v
        elif "smc" in s and smc_dir:
            t = smc_temps(smc_dir)
            if s["smc"] in t:
                values["smc/" + s["smc"]] = t[s["smc"]]
    # Ignore impossible readings (disconnected sensors often report 0 or -127).
    values = {k: v for k, v in values.items() if 5.0 < v < 130.0}
    return values, bool(values)


# ---------------------------------------------------------------- config / factory minimums

def deep_merge(base, over):
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(strict=False):
    try:
        with open(P(CONFIG_FILE)) as f:
            user = json.load(f)
    except FileNotFoundError:
        return dict(DEFAULT_CONFIG)
    except (OSError, ValueError) as e:
        if strict:
            raise
        log("config error (%s), using defaults" % e)
        return dict(DEFAULT_CONFIG)
    cfg = deep_merge(DEFAULT_CONFIG, user)
    # Presets given by the user replace the default list entirely only if they say so.
    return cfg


def save_user_config_key(key, value):
    path = P(CONFIG_FILE)
    try:
        with open(path) as f:
            user = json.load(f)
    except FileNotFoundError:
        user = {}
    user[key] = value
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(user, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def factory_minimums(fans, cfg):
    """Factory minimum per fan. Recorded the first time we see the fan in SMC automatic mode
    (before we ever change it) and kept in factory.json so a crash cannot make us forget it."""
    path = P(FACTORY_FILE)
    try:
        with open(path) as f:
            stored = json.load(f)
    except (OSError, ValueError):
        stored = {}
    changed = False
    for fan in fans:
        k = str(fan.n)
        if k not in stored:
            cur = fan.get("min")
            if cur is not None and not fan.get("manual"):
                stored[k] = cur
                changed = True
    if changed:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(stored, f, indent=2)
            f.write("\n")
    result = {}
    for fan in fans:
        k = str(fan.n)
        v = cfg.get("factory_min_override", {}).get(k, stored.get(k))
        if v is None:
            v = fan.get("min")
        result[fan.n] = int(v) if v is not None else None
    return result


# ---------------------------------------------------------------- control

def interpolate(curve, temp):
    pts = sorted((float(t), float(p)) for t, p in curve)
    if temp <= pts[0][0]:
        return pts[0][1]
    for (t0, p0), (t1, p1) in zip(pts, pts[1:]):
        if temp <= t1:
            return p0 + (p1 - p0) * (temp - t0) / (t1 - t0)
    return pts[-1][1]


def percent_to_rpm(percent, fmin, fmax):
    percent = max(0.0, min(100.0, percent))
    return int(round(fmin + (fmax - fmin) * percent / 100.0))


class Controller:
    def __init__(self, fans, factory, cfg, dry_run=False):
        self.fans = fans
        self.factory = factory
        self.cfg = cfg
        self.dry = dry_run
        self.written = {}  # fan.n -> last rpm written
        self.history = []
        self.in_auto = False
        self.failsafe = False

    def _write(self, fan, attr, value):
        if self.dry:
            log("dry-run: %s%s = %d" % (os.path.basename(fan.base), attr, value))
            return
        write_int(fan.f(attr), value)

    def restore_auto(self, reason=""):
        for fan in self.fans:
            fmin = self.factory.get(fan.n)
            try:
                if fan.has("manual") and fan.get("manual"):
                    self._write(fan, "manual", 0)
                if fmin is not None and fan.get("min") != fmin:
                    self._write(fan, "min", fmin)
            except OSError as e:
                log("restore fan%d failed: %s" % (fan.n, e))
        self.written.clear()
        if not self.in_auto:
            log("SMC automatic control restored%s" % (" (" + reason + ")" if reason else ""))
        self.in_auto = True

    def apply(self, fan, rpm, force=False):
        fmin = self.factory.get(fan.n) or fan.get("min") or 0
        fmax = fan.get("max") or rpm
        rpm = max(fmin, min(fmax, int(rpm)))
        last = self.written.get(fan.n)
        if not force and last is not None and abs(rpm - last) < self.cfg["min_change_rpm"] and rpm != fmax:
            return
        if last == rpm:
            return
        if self.cfg.get("method") == "manual":
            if not fan.get("manual"):
                self._write(fan, "manual", 1)
            self._write(fan, "output", rpm)
        else:
            self._write(fan, "min", rpm)
        self.written[fan.n] = rpm
        self.in_auto = False

    def step(self, smc_dir):
        preset_name = self.cfg.get("active_preset")
        preset = self.cfg.get("presets", {}).get(preset_name)
        if preset is None:
            log("unknown preset %r, using SMC auto" % preset_name)
            preset = {"mode": "auto"}
        mode = preset.get("mode", "auto")
        if mode == "auto":
            self.restore_auto("preset %s" % preset_name)
            return
        if mode == "max":
            for fan in self.fans:
                self.apply(fan, fan.get("max") or 0)
            return

        temps, ok = read_sensors(self.cfg, smc_dir)
        if not ok:
            if not self.failsafe:
                log("FAIL-SAFE: no temperature reading, fans to maximum")
            self.failsafe = True
            for fan in self.fans:
                self.apply(fan, fan.get("max") or 0, force=True)
            return
        if self.failsafe:
            log("temperature readings back")
            self.failsafe = False

        hottest = max(temps.values())
        n = max(1, int(self.cfg.get("smoothing_samples", 3)))
        self.history = (self.history + [hottest])[-n:]
        temp = sum(self.history) / len(self.history)
        if hottest >= self.cfg["emergency_temp_c"]:
            percent = 100.0
        elif mode == "fixed":
            percent = float(preset.get("percent", 100))
        else:
            percent = interpolate(preset["curve"], temp)

        for fan in self.fans:
            fmin = self.factory.get(fan.n) or fan.get("min") or 0
            fmax = fan.get("max") or fmin
            target = percent_to_rpm(percent, fmin, fmax)
            last = self.written.get(fan.n)
            if last is not None and target < last:
                target = max(target, last - int(self.cfg["ramp_down_rpm_per_step"]))
            before = self.written.get(fan.n)
            self.apply(fan, target)
            if self.written.get(fan.n) != before:
                log("temp %.1fC (max %.1fC) -> %d%% -> fan%d min %d rpm (now %s rpm)"
                    % (temp, hottest, percent, fan.n, self.written[fan.n], fan.get("input")))


# ---------------------------------------------------------------- daemon

HUD_NAMES = {"auto": "SMC auto", "cicho": "Cicho", "normalnie": "Normalnie", "max": "Max"}
_hud_last = [None]


def hud_label(ctl):
    if ctl.failsafe:
        return "AWARIA CZUJNIKÓW – max"
    name = ctl.cfg.get("active_preset")
    preset = ctl.cfg.get("presets", {}).get(name, {})
    if preset.get("mode") == "fixed":
        return "Stałe %s%%" % preset.get("percent", "?")
    return HUD_NAMES.get(name, str(name))


def write_hud_state(text, dry_run=False):
    """Mode text for hud.sh in /var/run (tmpfs); None removes it. Written only when it changes."""
    if dry_run or text == _hud_last[0]:
        return
    _hud_last[0] = text
    path = P(HUD_STATE)
    try:
        if text is None:
            if os.path.exists(path):
                os.remove(path)
        else:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text + "\n")
    except OSError as e:
        log("hud state: %s" % e)


# ---------------------------------------------------------------- batocera.conf HUD switch

def conf_get(lines, key):
    for line in lines:
        k, sep, v = line.partition("=")
        if sep and k.strip() == key:
            return v.rstrip("\n")
    return None


def conf_set(lines, key, value):
    """Set or (value None) remove key=value; other lines untouched."""
    out, done = [], False
    for line in lines:
        k, sep, _ = line.partition("=")
        if sep and k.strip() == key:
            if value is not None and not done:
                out.append("%s=%s\n" % (key, value))
                done = True
            continue
        out.append(line)
    if value is not None and not done:
        if out and not out[-1].endswith("\n"):
            out[-1] += "\n"
        out.append("%s=%s\n" % (key, value))
    return out


def is_our_hud(hud, custom):
    """Our HUD, this version's layout or an older one (recognised by the hud.sh line)."""
    return hud == "custom" and ("exec=" + HUD_SCRIPT) in (custom or "")


# DejaVu Sans for the HUD text lines (game name, fan line), if the system has it. MangoHud cannot
# fall back per glyph, so font_file_text only covers text; numbers keep MangoHud's own font.
HUD_TEXT_FONTS = [
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/usr/share/fonts/DejaVuSans.ttf",
]


def hud_text_font():
    for path in HUD_TEXT_FONTS:
        if os.path.isfile(P(path)):
            return path
    for path in sorted(glob.glob(P("/usr/share/fonts") + "/**/DejaVuSans.ttf", recursive=True)):
        return path[len(ROOT):].replace(os.sep, "/")
    return None


def hud_custom_value():
    lines = list(HUD_LINES)
    font = hud_text_font()
    if font:
        lines.insert(1, "font_file_text=" + font)
    return "\\n".join(lines)


def hud_active():
    """True/False for the imacfan HUD in batocera.conf, None if the file cannot be read."""
    try:
        with open(P(BATOCERA_CONF), encoding="utf-8", errors="surrogateescape") as f:
            lines = f.readlines()
    except OSError:
        return None
    return is_our_hud(conf_get(lines, "global.hud"), conf_get(lines, "global.hud_custom"))


def hud_switch(on):
    """Turn the imacfan HUD on or off (same as 'imacfan hud on/off'). Returns the exit code."""
    return cmd_hud(argparse.Namespace(action="on" if on else "off"))


def cmd_hud(args):
    conf = P(BATOCERA_CONF)
    try:
        with open(conf, encoding="utf-8", errors="surrogateescape") as f:
            lines = f.readlines()
    except OSError as e:
        print("cannot read %s: %s" % (conf, e))
        return 1
    hud, custom = conf_get(lines, "global.hud"), conf_get(lines, "global.hud_custom")
    ours = is_our_hud(hud, custom)
    current = ours and custom == hud_custom_value()
    if args.action == "status":
        print("HUD: global.hud=%s, imacfan line %s" % (hud, "ON" if ours else "off"))
        return 0
    backup = P(HUD_BACKUP)
    if args.action == "on":
        if current:
            print("already on")
            return 0
        # Keep the very first previous values, so 'off' always returns to the user's own setup.
        if not os.path.exists(backup):
            os.makedirs(os.path.dirname(backup), exist_ok=True)
            with open(backup, "w", encoding="utf-8") as f:
                # An older imacfan HUD is not the user's own setup: 'off' should then remove it.
                prev = {"global.hud": None, "global.hud_custom": None} if ours else \
                    {"global.hud": hud, "global.hud_custom": custom}
                json.dump(prev, f, indent=2)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        bak_dir = P("/userdata/system/imacfan-backup/" + stamp)
        os.makedirs(bak_dir, exist_ok=True)
        with open(os.path.join(bak_dir, "batocera.conf"), "w", encoding="utf-8", errors="surrogateescape") as f:
            f.writelines(lines)
        lines = conf_set(conf_set(lines, "global.hud", "custom"), "global.hud_custom", hud_custom_value())
        msg = "HUD %s (backup: %s/batocera.conf). Takes effect at the next game start." % (
            "updated" if ours else "on", bak_dir)
    else:
        try:
            with open(backup, encoding="utf-8") as f:
                prev = json.load(f)
        except (OSError, ValueError):
            prev = {"global.hud": None, "global.hud_custom": None}
        if not ours:
            print("imacfan HUD is not active (global.hud=%s); nothing changed" % hud)
            return 0
        lines = conf_set(lines, "global.hud", prev.get("global.hud"))
        lines = conf_set(lines, "global.hud_custom", prev.get("global.hud_custom"))
        msg = "HUD restored: global.hud=%s" % prev.get("global.hud")
    tmp = conf + ".imacfan.tmp"
    with open(tmp, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.writelines(lines)
    os.replace(tmp, conf)
    if args.action == "off" and os.path.exists(backup):
        os.remove(backup)
    print(msg)
    return 0


def pid_running():
    pid = read_int(P(PIDFILE))
    if not pid:
        return None
    try:
        os.kill(pid, 0)
    except OSError:
        return None
    return pid


def cmd_run(args):
    smc = find_smc_dir(try_modprobe=True)
    if not smc:
        log("applesmc not found - nothing to control, exiting")
        return 2
    fans = list_fans(smc)
    cfg = load_config()
    factory = factory_minimums(fans, cfg)
    log("imacfan %s start, smc=%s, fans=%s, factory min=%s, preset=%s, method=%s%s"
        % (VERSION, smc, [f.n for f in fans], factory, cfg["active_preset"], cfg["method"],
           " DRY-RUN" if args.dry_run else ""))
    ctl = Controller(fans, factory, cfg, dry_run=args.dry_run)

    state = {"stop": False, "reload": False}

    def on_term(signum, frame):
        state["stop"] = True

    def on_hup(signum, frame):
        state["reload"] = True

    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGINT, on_term)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, on_hup)

    if not args.dry_run:
        try:
            os.makedirs(os.path.dirname(P(PIDFILE)), exist_ok=True)
            with open(P(PIDFILE), "w") as f:
                f.write("%d\n" % os.getpid())
        except OSError as e:
            log("cannot write pidfile: %s" % e)

    rc = 0
    try:
        ctl.restore_auto("start")
        ctl.in_auto = False
        steps = 0
        while not state["stop"]:
            if state["reload"]:
                state["reload"] = False
                try:
                    new = load_config(strict=True)
                    ctl.cfg = new
                    ctl.factory = factory_minimums(fans, new)
                    ctl.written.clear()
                    log("config reloaded, preset=%s" % new["active_preset"])
                except (OSError, ValueError) as e:
                    log("reload failed, keeping previous config: %s" % e)
            ctl.step(smc)
            write_hud_state(hud_label(ctl), args.dry_run)
            steps += 1
            if args.steps and steps >= args.steps:
                break
            # Sleep in small slices so SIGTERM is handled quickly.
            end = time.time() + float(ctl.cfg.get("interval_s", 2.0))
            while time.time() < end and not state["stop"] and not state["reload"]:
                time.sleep(0.1)
    except Exception as e:  # noqa: BLE001 - any crash must end in auto mode
        log("CRASH: %r" % e)
        rc = 1
    finally:
        ctl.in_auto = False
        ctl.restore_auto("exit")
        write_hud_state(None, args.dry_run)
        if not args.dry_run and read_int(P(PIDFILE)) == os.getpid():
            try:
                os.remove(P(PIDFILE))
            except OSError:
                pass
    return rc


# ---------------------------------------------------------------- CLI commands

def need_smc():
    smc = find_smc_dir(try_modprobe=True)
    if not smc:
        print("applesmc not found (is this an Intel Mac? try: modprobe applesmc)")
        sys.exit(2)
    return smc


def cmd_probe(args):
    print("imacfan %s probe (read-only)" % VERSION)
    print("kernel:", read_text("/proc/version") if not ROOT else "(test root)")
    print("dmi product:", read_text(P("/sys/class/dmi/id/product_name")))
    mods = read_text("/proc/modules") if not ROOT else ""
    print("applesmc module loaded:", "applesmc" in (mods or ""))
    smc = find_smc_dir(try_modprobe=False)
    print("applesmc dir:", smc)
    if smc:
        files = sorted(os.listdir(smc))
        print("files:", " ".join(x for x in files if x.startswith(("fan", "light", "key_count"))))
        print("key_count:", read_text(os.path.join(smc, "key_count")))
        for fan in list_fans(smc):
            writable = {a: os.access(fan.f(a), os.W_OK) for a in ("min", "manual", "output") if fan.has(a)}
            print("fan%d [%s]: %s writable=%s" % (fan.n, fan.label, fan.info(), writable))
        t = smc_temps(smc)
        print("smc temps (%d):" % len(t), ", ".join("%s=%.1f" % kv for kv in t.items()))
    for name, dirs in hwmon_devices().items():
        for d in dirs:
            t = hwmon_temps(d)
            print("hwmon %s (%s): %s" % (name, os.path.basename(d),
                                         ", ".join("%s=%.1f" % kv for kv in t.items()) or "-"))
    try:
        with open(P(FACTORY_FILE)) as f:
            print("stored factory min:", f.read().strip())
    except OSError:
        print("stored factory min: (none yet)")
    return 0


# ---------------------------------------------------------------- CPU / GPU info (display only)

def cpu_info(prev_stat=None):
    """Model, physical cores, logical threads, average MHz and load. Load needs the 'stat' value of
    an earlier call (prev_stat); without it load is None."""
    model, threads, cores, mhz = None, 0, set(), []
    phys = core = None
    for line in (read_text(P("/proc/cpuinfo")) or "").splitlines() + [""]:
        key, _, val = (x.strip() for x in line.partition(":"))
        if key == "processor":
            threads += 1
        elif key == "model name" and model is None:
            model = " ".join(val.split())
        elif key == "physical id":
            phys = val
        elif key == "core id":
            core = val
        elif key == "cpu MHz":
            try:
                mhz.append(float(val))
            except ValueError:
                pass
        elif not line.strip() and core is not None:
            cores.add((phys, core))
            phys = core = None
    stat = None
    first = (read_text(P("/proc/stat")) or "").split("\n", 1)[0].split()
    if first and first[0] == "cpu":
        nums = [int(x) for x in first[1:9]]
        stat = (sum(nums), nums[3] + nums[4])  # total, idle + iowait
    load = None
    if stat and prev_stat:
        dt, di = stat[0] - prev_stat[0], stat[1] - prev_stat[1]
        if dt > 0:
            load = max(0.0, min(100.0, 100.0 * (1 - di / dt)))
    return {"model": model, "threads": threads, "cores": len(cores) or None,
            "mhz": (sum(mhz) / len(mhz)) if mhz else None, "stat": stat, "load": load}


def gpu_info():
    """Discrete AMD GPUs from /sys/class/drm: load %, VRAM, current core clock."""
    out = []
    seen = set()
    for dev in sorted(glob.glob(P("/sys/class/drm/card[0-9]*/device"))):
        real = os.path.realpath(dev)
        if real in seen:
            continue
        seen.add(real)
        vendor = read_text(os.path.join(dev, "vendor"))
        if vendor != "0x1002":
            continue
        sclk = None
        for line in (read_text(os.path.join(dev, "pp_dpm_sclk")) or "").splitlines():
            if line.rstrip().endswith("*"):
                raw = line.split(":", 1)[-1].replace("*", "").strip()
                digits = "".join(ch for ch in raw if ch.isdigit())
                sclk = ("%.2f GHz" % (int(digits) / 1000.0)) if digits else raw
        out.append({
            "device": read_text(os.path.join(dev, "device")),
            "busy": read_int(os.path.join(dev, "gpu_busy_percent")),
            "vram_used": read_int(os.path.join(dev, "mem_info_vram_used")),
            "vram_total": read_int(os.path.join(dev, "mem_info_vram_total")),
            "sclk": sclk,
        })
    return out


def cmd_status(args):
    smc = need_smc()
    cfg = load_config()
    fans = list_fans(smc)
    factory = factory_minimums(fans, cfg)
    pid = pid_running()
    print("imacfan %s  daemon: %s  preset: %s  method: %s"
          % (VERSION, ("running pid %d" % pid) if pid else "stopped", cfg["active_preset"], cfg["method"]))
    for fan in fans:
        i = fan.info()
        print("fan%d %-6s %5s rpm  min %s (factory %s)  max %s  manual %s"
              % (fan.n, fan.label, i["input"], i["min"], factory[fan.n], i["max"], i["manual"]))
    temps, ok = read_sensors(cfg, smc)
    print("control temps:", ", ".join("%s=%.1fC" % kv for kv in temps.items()) if ok else "NONE (fail-safe)")
    c0 = cpu_info()
    time.sleep(0.5)
    c = cpu_info(c0["stat"])
    print("cpu: %s, %s cores / %s threads, %s MHz, load %s%%"
          % (c["model"], c["cores"], c["threads"], "%.0f" % c["mhz"] if c["mhz"] else "?",
             "%.0f" % c["load"] if c["load"] is not None else "?"))
    for g in gpu_info():
        print("gpu %s: load %s%%, vram %s/%s MiB, sclk %s"
              % (g["device"], g["busy"], (g["vram_used"] or 0) >> 20, (g["vram_total"] or 0) >> 20, g["sclk"]))
    return 0


def warn_daemon():
    pid = pid_running()
    if pid:
        print("note: daemon running (pid %d) will override this; stop it with: %s stop" % (pid, SERVICE))


def cmd_set(args):
    smc = need_smc()
    cfg = load_config()
    fans = list_fans(smc)
    factory = factory_minimums(fans, cfg)
    ctl = Controller(fans, factory, cfg)
    for fan in fans:
        if args.fan and fan.n != args.fan:
            continue
        ctl.apply(fan, args.rpm, force=True)
        print("fan%d min -> %d rpm (factory %s, max %s)" % (fan.n, ctl.written[fan.n], factory[fan.n], fan.get("max")))
    warn_daemon()
    return 0


def cmd_auto(args):
    smc = need_smc()
    cfg = load_config()
    fans = list_fans(smc)
    ctl = Controller(fans, factory_minimums(fans, cfg), cfg)
    ctl.restore_auto("command")
    warn_daemon()
    return 0


def notify_daemon():
    """Make the daemon pick up config changes: SIGHUP if running, else start the service.
    Returns 'reloaded', 'started' or 'not-installed'."""
    pid = pid_running()
    if pid:
        os.kill(pid, signal.SIGHUP)
        return "reloaded"
    if os.path.exists(P(SERVICE)):
        subprocess.call([P(SERVICE), "start"])
        return "started"
    return "not-installed"


def apply_preset(name):
    """Save the active preset and tell the daemon. Raises KeyError for an unknown preset."""
    cfg = load_config()
    if name not in cfg["presets"]:
        raise KeyError(name)
    save_user_config_key("active_preset", name)
    return notify_daemon()


FIXED_PRESET = "stale"


def set_fixed(percent):
    """Constant speed: store preset 'stale' = fixed percent and make it active."""
    percent = max(0, min(100, int(percent)))
    path = P(CONFIG_FILE)
    try:
        with open(path) as f:
            user = json.load(f)
    except FileNotFoundError:
        user = {}
    presets = dict(user.get("presets", {}))
    presets[FIXED_PRESET] = {"mode": "fixed", "percent": percent}
    save_user_config_key("presets", presets)
    return apply_preset(FIXED_PRESET)


def snapshot(prev_cpu_stat=None):
    """Everything the status screen shows, as plain data (no sysfs writes except factory.json).
    Pass the previous snapshot's ['cpu']['stat'] to get CPU load."""
    smc = find_smc_dir(try_modprobe=False)
    cfg = load_config()
    out = {"smc": smc, "preset": cfg["active_preset"], "presets": cfg["presets"],
           "daemon": pid_running(), "fans": [], "temps": {}, "temps_ok": False,
           "cpu": cpu_info(prev_cpu_stat), "gpus": gpu_info()}
    if smc:
        fans = list_fans(smc)
        factory = factory_minimums(fans, cfg)
        for fan in fans:
            i = fan.info()
            i.update(n=fan.n, label=fan.label, factory=factory[fan.n])
            out["fans"].append(i)
        out["temps"], out["temps_ok"] = read_sensors(cfg, smc)
    return out


def cmd_preset(args):
    try:
        how = apply_preset(args.name)
    except KeyError:
        print("unknown preset %r; available: %s" % (args.name, ", ".join(load_config()["presets"])))
        return 1
    print("preset:", args.name)
    if how == "not-installed":
        print("daemon not installed/running; preset saved for next start")
    return 0


def cmd_fixed(args):
    how = set_fixed(args.percent)
    print("constant speed %d%% (preset %s)" % (max(0, min(100, args.percent)), FIXED_PRESET))
    if how == "not-installed":
        print("daemon not installed/running; saved for next start")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="imacfan", description="iMac fan control for Batocera (applesmc)")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("probe", help="read-only hardware report")
    sub.add_parser("status", help="fans, temps, daemon state")
    s = sub.add_parser("set", help="raise fan minimum to RPM (clamped to factory min..max)")
    s.add_argument("rpm", type=int)
    s.add_argument("--fan", type=int, default=0, help="only this fan (1..n)")
    sub.add_parser("auto", help="give control back to the SMC (factory minimum, manual off)")
    s = sub.add_parser("preset", help="switch preset (auto, cicho, normalnie, max, ...)")
    s.add_argument("name")
    s = sub.add_parser("fixed", help="constant speed in percent (0 = factory min, 100 = max)")
    s.add_argument("percent", type=int)
    s = sub.add_parser("hud", help="in-game HUD (MangoHud) with fan speed: on, off, status")
    s.add_argument("action", choices=("on", "off", "status"))
    s = sub.add_parser("run", help="run the control loop (used by the service)")
    s.add_argument("--dry-run", action="store_true", help="log what would be written, write nothing")
    s.add_argument("--steps", type=int, default=0, help="stop after N steps (testing)")
    sub.add_parser("version")
    args = ap.parse_args(argv)
    if args.cmd == "version":
        print(VERSION)
        return 0
    fn = {"probe": cmd_probe, "status": cmd_status, "set": cmd_set, "auto": cmd_auto,
          "preset": cmd_preset, "fixed": cmd_fixed, "hud": cmd_hud, "run": cmd_run}.get(args.cmd)
    if not fn:
        ap.print_help()
        return 1
    try:
        return fn(args)
    except PermissionError as e:
        print("permission denied (%s) - run as root" % e)
        return 13


if __name__ == "__main__":
    sys.exit(main())
