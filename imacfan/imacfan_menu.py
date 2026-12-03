#!/usr/bin/env python3
"""Fullscreen fan settings screen for Batocera (launched from Ports > "Wentylator Ustawienia").

Pad or keyboard: up/down = choose, left/right = change constant speed, A/Enter = apply,
B/Esc = back to EmulationStation. Shows live fan speed and temperatures.

The menu logic (MenuModel) does not need pygame, so it can be tested anywhere; pygame is only
imported in main(). Display setup follows the G'AIM'E calibration screen (labwc Wayland or Xorg).
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imacfan  # noqa: E402

IDLE_TIMEOUT_S = 300
FIXED_STEP = 5

LABELS = {
    "auto": "Auto (fabryczne sterowanie SMC)",
    "cicho": "Cicho",
    "normalnie": "Normalnie",
    "max": "Maksymalnie",
}
ORDER = ["auto", "cicho", "normalnie", "max"]


class MenuModel:
    """Rows: presets, constant speed, close. handle() takes 'up', 'down', 'left', 'right', 'ok', 'back'
    and returns 'quit' when the screen should close."""

    def __init__(self, apply_preset=imacfan.apply_preset, set_fixed=imacfan.set_fixed,
                 hud_active=imacfan.hud_active, hud_switch=imacfan.hud_switch):
        self._apply_preset = apply_preset
        self._set_fixed = set_fixed
        self._hud_active = hud_active
        self._hud_switch = hud_switch
        self.hud = None
        self.cursor = 0
        self.message = ""
        self.message_until = 0.0
        self.snap = {}
        self.fixed = 50
        self.rows = []
        self.refresh(first=True)

    def refresh(self, first=False):
        prev = (self.snap.get("cpu") or {}).get("stat") if getattr(self, "snap", None) else None
        self.snap = imacfan.snapshot(prev)
        presets = self.snap.get("presets", {})
        names = [n for n in ORDER if n in presets]
        names += sorted(n for n in presets if n not in ORDER and n != imacfan.FIXED_PRESET)
        self.hud = self._hud_active()
        rows = [("preset", n) for n in names] + [("fixed", None)]
        if self.hud is not None:
            rows.append(("hud", None))
        rows.append(("close", None))
        if first:
            stale = presets.get(imacfan.FIXED_PRESET, {})
            self.fixed = int(stale.get("percent", 50))
            active = self.snap.get("preset")
            for i, r in enumerate(rows):
                if (r == ("preset", active)) or (r[0] == "fixed" and active == imacfan.FIXED_PRESET):
                    self.cursor = i
        self.rows = rows
        self.cursor = min(self.cursor, len(rows) - 1)

    def row_text(self, row):
        kind, name = row
        if kind == "preset":
            return LABELS.get(name, name)
        if kind == "fixed":
            return "Stałe obroty:  <  %d%%  >" % self.fixed
        if kind == "hud":
            return "HUD w grach z obrotami:  %s" % ("włączony" if self.hud else "wyłączony")
        return "Zamknij"

    def is_active(self, row):
        active = self.snap.get("preset")
        return (row[0] == "preset" and row[1] == active) or (row[0] == "fixed" and active == imacfan.FIXED_PRESET)

    def say(self, text, seconds=3.0):
        self.message = text
        self.message_until = time.time() + seconds

    def handle(self, action):
        row = self.rows[self.cursor]
        if action == "up":
            self.cursor = (self.cursor - 1) % len(self.rows)
        elif action == "down":
            self.cursor = (self.cursor + 1) % len(self.rows)
        elif action in ("left", "right") and row[0] == "fixed":
            self.fixed = max(0, min(100, self.fixed + (FIXED_STEP if action == "right" else -FIXED_STEP)))
        elif action == "back":
            return "quit"
        elif action == "ok":
            if row[0] == "close":
                return "quit"
            try:
                if row[0] == "hud":
                    turn_on = not self.hud
                    if self._hud_switch(turn_on) != 0:
                        raise RuntimeError("nie udało się zmienić batocera.conf")
                    self.say("HUD %s – zadziała od następnego uruchomienia gry"
                             % ("włączony" if turn_on else "wyłączony"))
                    self.refresh()
                    return None
                if row[0] == "preset":
                    how = self._apply_preset(row[1])
                    done = "Ustawiono: %s" % self.row_text(row)
                else:
                    how = self._set_fixed(self.fixed)
                    done = "Ustawiono stałe obroty %d%%" % self.fixed
            except Exception as e:  # noqa: BLE001 - show it on screen instead of crashing to ES
                self.say("Błąd: %s" % e, 6)
                return None
            if how == "not-installed":
                done += " (usługa nie jest zainstalowana)"
            self.say(done)
            self.refresh()
        return None

    def status_lines(self):
        """Rows for the status panel: (kind, left, right, extra). kind is 'head', 'row', 'bar' (extra =
        fan dict), 'warn' or 'gap'."""
        s = self.snap
        if not s.get("smc"):
            return [("warn", "Brak sterownika applesmc – nie ma czym sterować.", "", None)]
        preset = s.get("preset")
        if preset == imacfan.FIXED_PRESET:
            preset_txt = "stałe %s%%" % s.get("presets", {}).get(preset, {}).get("percent", "?")
        else:
            preset_txt = LABELS.get(preset, preset).split(" (")[0]
        out = [("row" if s.get("daemon") else "warn", "Usługa", "działa" if s.get("daemon") else "ZATRZYMANA", None),
               ("row", "Tryb", preset_txt, None),
               ("gap", "", "", None)]
        for f in s.get("fans", []):
            out.append(("head", "Wentylator %d (%s)" % (f["n"], f["label"]), "%s obr./min" % f["input"], None))
            out.append(("bar", "", "", f))
            out.append(("row", "Min teraz / fabr. / max", "%s / %s / %s" % (f["min"], f["factory"], f["max"]), None))
            if f.get("manual"):
                out.append(("warn", "Tryb ręczny SMC", "włączony", None))
            out.append(("gap", "", "", None))

        temps = dict(s.get("temps", {})) if s.get("temps_ok") else {}
        cpu_t = next((v for k, v in temps.items() if k.startswith("coretemp/Package")), None)
        cores = {k: v for k, v in temps.items() if k.startswith("coretemp/Core")}
        gpu_t = temps.get("amdgpu/edge")
        rest = {k: v for k, v in temps.items()
                if not k.startswith("coretemp/") and k != "amdgpu/edge"}
        if cpu_t is None and cores:
            cpu_t = max(cores.values())

        c = s.get("cpu") or {}
        out.append((head_kind(cpu_t), "Procesor", fmt_temp(cpu_t), None))
        out.append(("row", "Obciążenie / taktowanie", "%s / %s" % (
            fmt_pct(c.get("load")), "%.1f GHz" % (c["mhz"] / 1000.0) if c.get("mhz") else "–"), None))
        out.append(("row", "Rdzenie / wątki", "%s / %s" % (c.get("cores") or "–", c.get("threads") or "–"), None))
        if cores:
            hot = max(cores.values())
            out.append(("warn" if hot >= 85 else "row", "Najcieplejszy rdzeń (z %d)" % len(cores), fmt_temp(hot), None))
        out.append(("gap", "", "", None))

        gpus = s.get("gpus") or []
        g = gpus[0] if gpus else {}
        out.append((head_kind(gpu_t), "Karta graficzna", fmt_temp(gpu_t), None))
        if g:
            out.append(("row", "Obciążenie / taktowanie", "%s / %s" % (fmt_pct(g.get("busy")), g.get("sclk") or "–"), None))
            if g.get("vram_total"):
                out.append(("row", "Pamięć VRAM", "%.1f / %.1f GB" % ((g.get("vram_used") or 0) / 2.0 ** 30,
                                                                      g["vram_total"] / 2.0 ** 30), None))
        elif gpu_t is None:
            out.append(("row", "Brak danych karty AMD", "", None))
        for k, v in sorted(rest.items()):
            out.append(("warn" if v >= 85 else "row", sensor_name(k), fmt_temp(v), None))
        if not s.get("temps_ok"):
            out.append(("gap", "", "", None))
            out.append(("warn", "Brak odczytu temperatur", "wentylator na maksimum", None))
        return out


def fmt_temp(v):
    return "–" if v is None else "%.1f °C" % v


def fmt_pct(v):
    return "–" if v is None else "%.0f%%" % v


def head_kind(temp):
    return "headwarn" if temp is not None and temp >= 85 else "head"


def sensor_name(key):
    """'coretemp/Package id 0' -> 'CPU', 'coretemp/Core 3' -> 'CPU rdzeń 3', 'amdgpu/edge' -> 'GPU'."""
    dev, _, label = key.partition("/")
    if dev == "coretemp":
        if label.startswith("Package"):
            return "CPU"
        if label.startswith("Core "):
            return "CPU rdzeń " + label[5:]
        return "CPU " + label
    if dev == "amdgpu":
        return "GPU" if label == "edge" else "GPU " + label
    if dev == "smc":
        return "SMC " + label
    return key


# ---------------------------------------------------------------- pygame front end

def setup_display_env():
    os.environ.setdefault("XDG_RUNTIME_DIR", "/var/run")
    if os.path.exists(os.path.join(os.environ["XDG_RUNTIME_DIR"], os.environ.get("WAYLAND_DISPLAY", "wayland-0"))):
        os.environ.setdefault("WAYLAND_DISPLAY", "wayland-0")
        os.environ.setdefault("SDL_VIDEODRIVER", "wayland")
    else:
        os.environ.setdefault("DISPLAY", ":0")
        os.environ.setdefault("SDL_VIDEODRIVER", "x11")
        if "XAUTHORITY" not in os.environ:
            import glob
            for auth in ["/var/lib/.Xauthority"] + sorted(glob.glob("/userdata/system/.serverauth.*"),
                                                          key=os.path.getmtime, reverse=True):
                if os.path.exists(auth):
                    os.environ["XAUTHORITY"] = auth
                    break


class Input:
    """Turns keyboard, SDL game controllers and plain joysticks into menu actions."""

    def __init__(self, pygame):
        self.pg = pygame
        pygame.key.set_repeat(350, 90)
        pygame.joystick.init()
        self.controllers = []
        self.controller_ids = set()
        self.joysticks = []
        try:
            from pygame._sdl2 import controller
            controller.init()
            for i in range(controller.get_count()):
                if controller.is_controller(i):
                    c = controller.Controller(i)
                    self.controllers.append(c)
                    self.controller_ids.add(c.as_joystick().get_instance_id())
            self.ctl = controller
        except Exception:  # noqa: BLE001 - older pygame: plain joysticks only
            self.ctl = None
        for i in range(pygame.joystick.get_count()):
            j = pygame.joystick.Joystick(i)
            if j.get_instance_id() not in self.controller_ids:
                self.joysticks.append(j)
        self.axis_state = {}
        self.held = None
        self.held_next = 0.0

    def _axis(self, key, value, neg, pos):
        prev = self.axis_state.get(key, 0)
        cur = -1 if value < -0.6 else (1 if value > 0.6 else (prev if abs(value) > 0.3 else 0))
        self.axis_state[key] = cur
        if cur != prev:
            self.held = (neg if cur < 0 else pos) if cur else None
            self.held_next = time.time() + 0.4
            if cur:
                return neg if cur < 0 else pos
        return None

    def _hold(self, action, down):
        if down:
            self.held, self.held_next = action, time.time() + 0.4
        elif self.held == action:
            self.held = None
        return action if down else None

    def repeat(self):
        if self.held and time.time() >= self.held_next:
            self.held_next = time.time() + 0.1
            return self.held
        return None

    def action(self, ev):
        pg = self.pg
        if ev.type == pg.KEYDOWN:
            return {pg.K_UP: "up", pg.K_DOWN: "down", pg.K_LEFT: "left", pg.K_RIGHT: "right",
                    pg.K_RETURN: "ok", pg.K_KP_ENTER: "ok", pg.K_SPACE: "ok",
                    pg.K_ESCAPE: "back", pg.K_BACKSPACE: "back", pg.K_q: "back"}.get(ev.key)
        cb_down = getattr(pg, "CONTROLLERBUTTONDOWN", None)
        cb_up = getattr(pg, "CONTROLLERBUTTONUP", None)
        if cb_down is not None and ev.type in (cb_down, cb_up):
            m = {pg.CONTROLLER_BUTTON_DPAD_UP: "up", pg.CONTROLLER_BUTTON_DPAD_DOWN: "down",
                 pg.CONTROLLER_BUTTON_DPAD_LEFT: "left", pg.CONTROLLER_BUTTON_DPAD_RIGHT: "right"}
            if ev.button in m:
                return self._hold(m[ev.button], ev.type == cb_down)
            if ev.type == cb_down:
                if ev.button in (pg.CONTROLLER_BUTTON_A, pg.CONTROLLER_BUTTON_START):
                    return "ok"
                if ev.button in (pg.CONTROLLER_BUTTON_B, pg.CONTROLLER_BUTTON_BACK, pg.CONTROLLER_BUTTON_GUIDE):
                    return "back"
            return None
        if ev.type == getattr(pg, "CONTROLLERAXISMOTION", -1):
            v = ev.value / 32767.0
            if ev.axis == pg.CONTROLLER_AXIS_LEFTX:
                return self._axis(("c", ev.instance_id, "x"), v, "left", "right")
            if ev.axis == pg.CONTROLLER_AXIS_LEFTY:
                return self._axis(("c", ev.instance_id, "y"), v, "up", "down")
            return None
        if ev.type == getattr(pg, "CONTROLLERDEVICEADDED", -1) and self.ctl:
            try:
                c = self.ctl.Controller(ev.device_index)
                self.controllers.append(c)
                self.controller_ids.add(c.as_joystick().get_instance_id())
            except Exception:  # noqa: BLE001
                pass
            return None
        # Plain joysticks (no SDL mapping). Events from mapped controllers are ignored here.
        if getattr(ev, "instance_id", None) in self.controller_ids:
            return None
        if ev.type == pg.JOYHATMOTION:
            x, y = ev.value
            act = "left" if x < 0 else "right" if x > 0 else "up" if y > 0 else "down" if y < 0 else None
            self.held, self.held_next = act, time.time() + 0.4
            return act
        if ev.type == pg.JOYAXISMOTION and ev.axis in (0, 1):
            neg, pos = ("left", "right") if ev.axis == 0 else ("up", "down")
            return self._axis(("j", ev.instance_id, ev.axis), ev.value, neg, pos)
        if ev.type == pg.JOYBUTTONDOWN:
            return "ok" if ev.button == 0 else "back" if ev.button == 1 else None
        if ev.type == pg.JOYDEVICEADDED:
            j = pg.joystick.Joystick(ev.device_index)
            if j.get_instance_id() not in self.controller_ids:
                self.joysticks.append(j)
        return None


def draw(pg, screen, fonts, model):
    W, H = screen.get_size()
    big, font, small = fonts
    screen.fill((16, 18, 24))
    x0 = W // 12
    y = H // 14
    screen.blit(big.render("Wentylator iMac", True, (235, 235, 240)), (x0, y))
    y += int(big.get_linesize() * 1.6)
    for i, row in enumerate(model.rows):
        selected = i == model.cursor
        active = model.is_active(row)
        if selected:
            pg.draw.rect(screen, (45, 70, 120), (x0 - 16, y - 6, int(W * 0.56) - 56 - x0, font.get_linesize() + 12),
                         border_radius=8)
        color = (120, 220, 140) if active else (230, 230, 235)
        mark = "*  " if active else "    "
        screen.blit(font.render(mark + model.row_text(row), True, color), (x0, y))
        y += int(font.get_linesize() * 1.5)

    # Status panel on the right: a rounded box with name/value columns.
    sx = int(W * 0.56)
    sw = W - sx - W // 14
    sy = H // 14 + big.get_linesize() // 4
    pg.draw.rect(screen, (26, 29, 38), (sx - 24, sy - 18, sw + 48, H - sy - H // 7), border_radius=12)
    line_h = int(small.get_linesize() * 1.25)
    for kind, left, right, extra in model.status_lines():
        if kind == "gap":
            sy += line_h // 2
            continue
        if kind == "bar":
            fmax = extra.get("max") or 1
            bh = max(8, line_h // 3)
            pg.draw.rect(screen, (50, 55, 70), (sx, sy, sw, bh), border_radius=bh // 2)
            cur = min(1.0, (extra.get("input") or 0) / fmax)
            pg.draw.rect(screen, (90, 160, 240), (sx, sy, max(bh, int(sw * cur)), bh), border_radius=bh // 2)
            for val, col in ((extra.get("factory"), (150, 150, 160)), (extra.get("min"), (250, 210, 90))):
                if val:
                    mx = sx + int(sw * min(1.0, val / fmax))
                    pg.draw.line(screen, col, (mx, sy - 4), (mx, sy + bh + 4), 3)
            sy += bh + line_h // 2
            continue
        f = font if kind in ("head", "headwarn") else small
        col = {"head": (235, 235, 240), "headwarn": (250, 140, 110),
               "warn": (250, 140, 110)}.get(kind, (195, 200, 212))
        screen.blit(f.render(left, True, col), (sx, sy))
        if right:
            img = f.render(right, True, col)
            screen.blit(img, (sx + sw - img.get_width(), sy))
        sy += int(f.get_linesize() * 1.2) if f is font else line_h

    if model.message and time.time() < model.message_until:
        screen.blit(font.render(model.message, True, (250, 210, 90)), (x0, H - H // 6))
    hint = "Góra/dół: wybór   Lewo/prawo: zmiana   A / Enter: zatwierdź   B / Esc: wyjście   * = aktywny"
    screen.blit(small.render(hint, True, (140, 145, 160)), (x0, H - H // 12))
    pg.display.flip()


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--screenshot", help="render one frame to this PNG and exit (testing)")
    args = ap.parse_args(argv)

    if not args.screenshot:
        setup_display_env()
    import pygame
    pygame.init()
    if args.screenshot:
        screen = pygame.display.set_mode((1280, 720))
    else:
        screen = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
        pygame.mouse.set_visible(False)
    H = screen.get_size()[1]
    fonts = (pygame.font.Font(None, max(40, H // 14)), pygame.font.Font(None, max(28, H // 22)),
             pygame.font.Font(None, max(22, H // 30)))
    model = MenuModel()
    if args.screenshot:
        model.say("Podgląd")
        draw(pygame, screen, fonts, model)
        pygame.image.save(screen, args.screenshot)
        pygame.quit()
        return 0

    inp = Input(pygame)
    clock = pygame.time.Clock()
    last_refresh = last_input = time.time()
    running = True
    while running:
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                running = False
                break
            act = inp.action(ev)
            if act:
                last_input = time.time()
                if model.handle(act) == "quit":
                    running = False
                    break
        act = inp.repeat()
        if running and act in ("up", "down", "left", "right"):
            model.handle(act)
        if time.time() - last_refresh >= 1.0:
            model.refresh()
            last_refresh = time.time()
        if time.time() - last_input > IDLE_TIMEOUT_S:
            running = False
        draw(pygame, screen, fonts, model)
        clock.tick(30)
    pygame.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
