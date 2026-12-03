"""Offline tests against a fake sysfs tree. Run: python tests/test_imacfan.py"""
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "imacfan"))


def build_tree(root, cpu_temp=50.0, gpu_temp=45.0):
    smc = os.path.join(root, "sys/devices/platform/applesmc.768")
    os.makedirs(smc)
    vals = {"fan1_input": 1200, "fan1_min": 1200, "fan1_max": 2700, "fan1_manual": 0,
            "fan1_output": 1200, "temp1_input": 41000}
    for k, v in vals.items():
        with open(os.path.join(smc, k), "w") as f:
            f.write("%d\n" % v)
    with open(os.path.join(smc, "fan1_label"), "w") as f:
        f.write("Main\n")
    with open(os.path.join(smc, "temp1_label"), "w") as f:
        f.write("TC0P\n")
    for i, (name, label, t) in enumerate([("coretemp", "Package id 0", cpu_temp),
                                          ("amdgpu", "edge", gpu_temp),
                                          ("amdgpu", "junction", 99.0)]):
        d = os.path.join(root, "sys/class/hwmon/hwmon%d" % i)
        os.makedirs(d)
        open(os.path.join(d, "name"), "w").write(name + "\n")
        open(os.path.join(d, "temp1_input"), "w").write("%d\n" % int(t * 1000))
        open(os.path.join(d, "temp1_label"), "w").write(label + "\n")
    proc = os.path.join(root, "proc")
    os.makedirs(proc)
    with open(os.path.join(proc, "cpuinfo"), "w") as f:
        for i in range(12):
            f.write("processor\t: %d\nmodel name\t: Intel(R) Core(TM) i7-8700 CPU @ 3.20GHz\n"
                    "cpu MHz\t\t: %d.000\nphysical id\t: 0\ncore id\t\t: %d\n\n" % (i, 3900 + i, i % 6))
    with open(os.path.join(proc, "stat"), "w") as f:
        f.write("cpu  1000 0 500 8000 500 0 0 0 0 0\ncpu0 1 2 3 4\n")
    drm = os.path.join(root, "sys/class/drm/card0/device")
    os.makedirs(drm)
    for k, v in {"vendor": "0x1002", "device": "0x67ef", "gpu_busy_percent": "37",
                 "mem_info_vram_used": str(1288490188), "mem_info_vram_total": str(4 * 2 ** 30),
                 "pp_dpm_sclk": "0: 300Mhz\n1: 1000Mhz *\n2: 1300Mhz"}.items():
        with open(os.path.join(drm, k), "w") as f:
            f.write(v + "\n")
    return smc


def rd(smc, attr):
    return int(open(os.path.join(smc, attr)).read())


def set_temp(root, idx, t):
    open(os.path.join(root, "sys/class/hwmon/hwmon%d/temp1_input" % idx), "w").write("%d\n" % int(t * 1000))


class T(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.smc = build_tree(self.root)
        os.environ["IMACFAN_ROOT"] = self.root
        if "imacfan" in sys.modules:
            del sys.modules["imacfan"]
        import imacfan
        self.m = imacfan

    def tearDown(self):
        shutil.rmtree(self.root)

    def ctl(self, preset="normalnie", **over):
        m = self.m
        cfg = m.deep_merge(m.DEFAULT_CONFIG, dict(active_preset=preset, **over))
        fans = m.list_fans(self.smc)
        return m.Controller(fans, m.factory_minimums(fans, cfg), cfg)

    def test_factory_recorded(self):
        self.ctl()
        data = json.load(open(os.path.join(self.root, "userdata/system/configs/imacfan/factory.json")))
        self.assertEqual(data, {"1": 1200})

    def test_junction_ignored_curve(self):
        c = self.ctl()
        temps, ok = self.m.read_sensors(c.cfg, self.smc)
        self.assertNotIn("amdgpu/junction", temps)
        c.step(self.smc)  # 50C, below 55 -> factory minimum
        self.assertEqual(rd(self.smc, "fan1_min"), 1200)
        set_temp(self.root, 0, 70)
        c.cfg["smoothing_samples"] = 1
        c.history = []
        c.step(self.smc)  # 70C -> 15 + 25 * 5/10 = 27.5% -> 1612
        self.assertEqual(rd(self.smc, "fan1_min"), 1612)
        self.assertEqual(rd(self.smc, "fan1_manual"), 0)

    def test_never_below_factory_and_max_cap(self):
        c = self.ctl()
        c.apply(c.fans[0], 500, force=True)
        self.assertEqual(rd(self.smc, "fan1_min"), 1200)
        c.apply(c.fans[0], 9000, force=True)
        self.assertEqual(rd(self.smc, "fan1_min"), 2700)

    def test_ramp_down_limited(self):
        c = self.ctl(smoothing_samples=1)
        set_temp(self.root, 0, 90)
        c.step(self.smc)
        self.assertEqual(rd(self.smc, "fan1_min"), 2700)
        set_temp(self.root, 0, 40)
        c.step(self.smc)
        self.assertEqual(rd(self.smc, "fan1_min"), 2600)

    def test_failsafe_no_temps(self):
        c = self.ctl()
        for i in range(3):
            os.remove(os.path.join(self.root, "sys/class/hwmon/hwmon%d/temp1_input" % i))
        c.step(self.smc)
        self.assertEqual(rd(self.smc, "fan1_min"), 2700)

    def test_emergency(self):
        c = self.ctl(preset="cicho")
        set_temp(self.root, 1, 96)
        c.step(self.smc)
        self.assertEqual(rd(self.smc, "fan1_min"), 2700)

    def test_auto_restores(self):
        c = self.ctl(preset="max")
        c.step(self.smc)
        self.assertEqual(rd(self.smc, "fan1_min"), 2700)
        c.restore_auto("test")
        self.assertEqual(rd(self.smc, "fan1_min"), 1200)

    def test_manual_method_and_restore(self):
        c = self.ctl(preset="max", method="manual")
        c.step(self.smc)
        self.assertEqual(rd(self.smc, "fan1_manual"), 1)
        self.assertEqual(rd(self.smc, "fan1_output"), 2700)
        c.restore_auto("test")
        self.assertEqual(rd(self.smc, "fan1_manual"), 0)

    def test_factory_survives_crash(self):
        c = self.ctl(preset="max")
        c.step(self.smc)  # min now 2700, as if the process died here
        c2 = self.ctl()
        self.assertEqual(c2.factory[1], 1200)

    def test_run_loop_restores_on_exit(self):
        cfgdir = os.path.join(self.root, "userdata/system/configs/imacfan")
        os.makedirs(cfgdir, exist_ok=True)
        json.dump({"active_preset": "max", "interval_s": 0.01}, open(os.path.join(cfgdir, "config.json"), "w"))
        os.makedirs(os.path.join(self.root, "var/run"), exist_ok=True)
        rc = self.m.main(["run", "--steps", "2"])
        self.assertEqual(rc, 0)
        self.assertEqual(rd(self.smc, "fan1_min"), 1200)
        self.assertFalse(os.path.exists(os.path.join(self.root, "var/run/imacfan.pid")))

    def test_preset_cli_saves(self):
        self.assertEqual(self.m.main(["preset", "cicho"]), 0)
        cfg = self.m.load_config()
        self.assertEqual(cfg["active_preset"], "cicho")
        self.assertEqual(self.m.main(["preset", "nope"]), 1)

    def test_fixed_cli(self):
        self.assertEqual(self.m.main(["fixed", "130"]), 0)
        cfg = self.m.load_config()
        self.assertEqual(cfg["active_preset"], "stale")
        self.assertEqual(cfg["presets"]["stale"], {"mode": "fixed", "percent": 100})
        self.assertIn("cicho", cfg["presets"])  # defaults still merged in
        c = self.ctl(preset="stale", presets=cfg["presets"])
        c.step(self.smc)
        self.assertEqual(rd(self.smc, "fan1_min"), 2700)

    def test_menu_model(self):
        sys.modules.pop("imacfan_menu", None)
        import imacfan_menu
        calls = []
        hud = [False]
        mm = imacfan_menu.MenuModel(apply_preset=lambda n: calls.append(("p", n)) or "reloaded",
                                    set_fixed=lambda p: calls.append(("f", p)) or "reloaded",
                                    hud_active=lambda: hud[0],
                                    hud_switch=lambda on: calls.append(("h", on)) or hud.__setitem__(0, on) or 0)
        kinds = [r for r in mm.rows]
        self.assertEqual(kinds[0], ("preset", "auto"))
        self.assertEqual(kinds[-3:], [("fixed", None), ("hud", None), ("close", None)])
        self.assertEqual(mm.rows[mm.cursor], ("preset", "normalnie"))  # starts on the active preset
        mm.handle("up")
        mm.handle("ok")
        self.assertEqual(calls[-1], ("p", "cicho"))
        mm.cursor = len(mm.rows) - 3
        mm.handle("right")
        mm.handle("right")
        mm.handle("ok")
        self.assertEqual(calls[-1], ("f", 60))
        lines = mm.status_lines()
        self.assertTrue(any(x[1].startswith("Wentylator 1") for x in lines))
        self.assertIn(("head", "Procesor", "50.0 °C", None), lines)
        self.assertIn(("row", "Rdzenie / wątki", "6 / 12", None), lines)
        self.assertIn(("head", "Karta graficzna", "45.0 °C", None), lines)
        self.assertEqual(imacfan_menu.sensor_name("coretemp/Core 3"), "CPU rdzeń 3")
        mm.handle("down")
        mm.handle("ok")
        self.assertEqual(calls[-1], ("h", True))
        self.assertIn("włączony", mm.row_text(("hud", None)))
        mm.handle("down")
        self.assertEqual(mm.handle("ok"), "quit")
        self.assertEqual(mm.handle("back"), "quit")

    def test_cpu_gpu_info(self):
        c0 = self.m.cpu_info()
        self.assertEqual((c0["cores"], c0["threads"]), (6, 12))
        self.assertIsNone(c0["load"])
        self.assertIn("i7-8700", c0["model"])
        with open(os.path.join(self.root, "proc/stat"), "w") as f:
            f.write("cpu  1600 0 500 8300 600 0 0 0 0 0\n")  # +600 busy, +400 idle -> 60%
        c1 = self.m.cpu_info(c0["stat"])
        self.assertAlmostEqual(c1["load"], 60.0)
        g = self.m.gpu_info()
        self.assertEqual(len(g), 1)
        self.assertEqual((g[0]["busy"], g[0]["sclk"]), (37, "1.00 GHz"))

    def test_hud_on_off(self):
        conf = os.path.join(self.root, "userdata/system/batocera.conf")
        os.makedirs(os.path.dirname(conf), exist_ok=True)
        orig = "audio.volume=80\nglobal.hud=perf\nsnes.shaderset=none\n"
        with open(conf, "w", newline="\n") as f:
            f.write(orig)
        self.assertEqual(self.m.main(["hud", "on"]), 0)
        text = open(conf).read()
        self.assertIn("global.hud=custom\n", text)
        self.assertIn("custom_text=Wentylator\\nexec=/userdata/system/imacfan/hud.sh", text)
        self.assertIn("font_glyph_ranges=latin_ext_a", text)
        self.assertIn("audio.volume=80", text)
        self.assertEqual(self.m.main(["hud", "on"]), 0)  # idempotent
        self.assertEqual(self.m.main(["hud", "off"]), 0)
        self.assertEqual(open(conf).read(), orig)
        self.assertEqual(self.m.main(["hud", "off"]), 0)  # nothing to do
        self.assertEqual(open(conf).read(), orig)

    def test_hud_dejavu_text_font(self):
        self.assertNotIn("font_file_text", self.m.hud_custom_value())
        d = os.path.join(self.root, "usr/share/fonts/some/dir")
        os.makedirs(d)
        open(os.path.join(d, "DejaVuSans.ttf"), "w").close()
        self.assertIn("font_file_text=/usr/share/fonts/some/dir/DejaVuSans.ttf\\n", self.m.hud_custom_value())
        d2 = os.path.join(self.root, "usr/share/fonts/dejavu")
        os.makedirs(d2)
        open(os.path.join(d2, "DejaVuSans.ttf"), "w").close()
        self.assertIn("font_file_text=/usr/share/fonts/dejavu/DejaVuSans.ttf", self.m.hud_custom_value())
        self.assertIn("font_glyph_ranges=latin_ext_a", self.m.hud_custom_value())

    def test_hud_older_layout_recognised(self):
        conf = os.path.join(self.root, "userdata/system/batocera.conf")
        os.makedirs(os.path.dirname(conf), exist_ok=True)
        old = "global.hud=custom\nglobal.hud_custom=fps\\ncustom_text=Wentylator\\nexec=/userdata/system/imacfan/hud.sh\n"
        with open(conf, "w", newline="\n") as f:
            f.write(old)
        self.assertTrue(self.m.hud_active())
        self.assertEqual(self.m.main(["hud", "on"]), 0)  # updates to this version's layout
        self.assertIn("latin_ext_a", open(conf).read())
        self.assertEqual(self.m.main(["hud", "off"]), 0)  # no backup of the old values -> removed
        self.assertNotIn("global.hud", open(conf).read())

    def test_hud_state_written_and_removed(self):
        cfgdir = os.path.join(self.root, "userdata/system/configs/imacfan")
        os.makedirs(cfgdir, exist_ok=True)
        json.dump({"active_preset": "cicho", "interval_s": 0.01}, open(os.path.join(cfgdir, "config.json"), "w"))
        os.makedirs(os.path.join(self.root, "var/run"), exist_ok=True)
        c = self.ctl(preset="cicho")
        self.assertEqual(self.m.hud_label(c), "Cicho")
        c2 = self.ctl(preset="stale", presets={"stale": {"mode": "fixed", "percent": 40}})
        self.assertEqual(self.m.hud_label(c2), "Stałe 40%")
        self.m.write_hud_state("Cicho")
        self.assertEqual(open(os.path.join(self.root, "var/run/imacfan.hud"), encoding="utf-8").read(), "Cicho\n")
        self.assertEqual(self.m.main(["run", "--steps", "1"]), 0)
        self.assertFalse(os.path.exists(os.path.join(self.root, "var/run/imacfan.hud")))

    def test_probe_and_status(self):
        self.assertEqual(self.m.main(["probe"]), 0)
        self.assertEqual(self.m.main(["status"]), 0)


if __name__ == "__main__":
    unittest.main(verbosity=1)
