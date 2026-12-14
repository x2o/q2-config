#!/usr/bin/env python3
"""End-to-end test of the q2cfg restore flow against a fake Q2 printer.

Order mirrors real life:
  C  first run after an update (no stock snapshot yet) -> adopt + firmware diff
  A  clean firmware update: vendor changed lines you never touched
  B  overlapping edit: vendor bumped the exact line you customized
  D  round-trip hygiene: clean tree, CRLF preserved, dry run
All restores run with --no-push, to prove the on-printer mirror is enough.
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.abspath(os.path.join(HERE, "..", "bin", "q2cfg"))

DRIVER = os.path.abspath(os.path.join(HERE, "..", "bin", "q2-merge-printer.cfg"))

STOCK_V1 = """\
# Q2 printer config
[include MCU_ID.cfg]
[include timelapse.cfg]
[mcu THR]
serial: /dev/ttyS4
baud: 500000
[extruder]
step_pin: THR:PB9
rotation_distance: 53.7
gear_ratio: 1517:170
pressure_advance: 0.032
[verify_heater extruder]
check_gain_time: 20
hysteresis: 5
[verify_heater heater_bed]
check_gain_time: 60
[output_pin polar_cooler]
pin: PC13
pwm: false
[smart_output_pin polar_cooler]
[output_pin beeper]
pin: PC2
[bed_mesh]
speed: 100
horizontal_move_z: 5
mesh_min: 10,10
mesh_max: 260,260
probe_count: 8,8
algorithm: bicubic
bicubic_tension: 0.2
mesh_pps: 2, 2
[idle_timeout]
timeout: 43200
[include custom_settings.cfg]
[include ./KAMP/KAMP_Settings.cfg]
"""

# 01.03.04.01: vendor changed two settings you never touched, added a section
STOCK_V2 = (STOCK_V1
            .replace("check_gain_time: 20", "check_gain_time: 30")
            .replace("check_gain_time: 60", "check_gain_time: 90")
            .replace("[idle_timeout]",
                     "[gcode_arcs]\nresolution: 0.1\n[idle_timeout]"))

# 01.03.05.01: vendor changed other untouched lines + shipped a new file
STOCK_V3 = (STOCK_V2
            .replace("hysteresis: 5", "hysteresis: 8")
            .replace("baud: 500000",
                     "baud: 500000\n[force_move]\nenable_force_move: True"))

# 01.03.06.01: vendor bumps bed_mesh probe_count -> the line YOU edited
STOCK_V4 = STOCK_V3.replace("probe_count: 8,8", "probe_count: 9,9")

SAVE_TAIL = """#*# <---------------------- SAVE_CONFIG ---------------------->
#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.
#*#
#*# [extruder]
#*# control = pid
#*# pid_kp = 29.668
#*# pid_ki = 9.418
#*# pid_kd = 23.363
#*#
#*# [bed_mesh default]
#*# version = 1
#*# points =
#*# \t0.069766, 0.071484
"""

CUSTOM = "# my macros by x2o\r\n[gcode_macro HELLO]\r\ngcode:\r\n  M118 hi\r\n"
CUSTOM_STUB = "[gcode_macro STOCKJUNK]\ngcode:\n  M118 vendor\n"
MACRO = "# vendor macro lib\n[gcode_macro _km_options]\ngcode:\n"
KAMP = "[bed_mesh]\nprobe_count: 5,5\n"
TIMELAPSE = "[gcode_macro TIMELAPSE_TAKE_FRAME]\ngcode:\n  M118 frame\n"


def w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as f:
        f.write(text)


def r(path):
    with open(path, newline="") as f:
        return f.read()


def sh(cmd, env, ok=True, cwd=None):
    p = subprocess.run(cmd, shell=True, capture_output=True, text=True, env=env,
                       cwd=cwd)
    out = p.stdout + p.stderr
    if ok and p.returncode != 0:
        print("!! command failed: %s\n%s" % (cmd, out))
        raise SystemExit(1)
    return p.returncode, out


def my_edits(stock):
    """x2o's three real edits inside the vendor file."""
    return (stock
            .replace("probe_count: 8,8", "probe_count: 6,6")
            .replace("algorithm: bicubic", "algorithm: lagrange#bicubic")
            .replace("bicubic_tension: 0.2", "#bicubic_tension: 0.2")
            .replace("[smart_output_pin polar_cooler]",
                     "# [smart_output_pin polar_cooler]"))


def install_vendor(d, printer_cfg, stub_custom=False, new_file=None):
    """Simulate `firmware update`: config dir holds only vendor files."""
    w(os.path.join(d, "printer.cfg"), printer_cfg)
    w(os.path.join(d, "timelapse.cfg"), TIMELAPSE)
    w(os.path.join(d, "moonraker.conf"), "[server]\nhost: 0.0.0.0\n")
    w(os.path.join(d, "crowsnest.conf"), "[crowsnest]\nport: 8080\n")
    w(os.path.join(d, "saved_variables.cfg"), "[Variables]\nbox=1\n")
    w(os.path.join(d, "MCU_ID.cfg"),
      "[mcu]\nserial: /dev/serial/by-id/usb-Klipper_QIDI_MAIN_V2-if00\n")
    if stub_custom:
        w(os.path.join(d, "custom_settings.cfg"), CUSTOM_STUB)
    for name in (new_file or []):
        w(os.path.join(d, name), "[ai_func_manager]\n")


def install_mine(d, printer_cfg):
    """x2o's config as it lives on the printer before any update."""
    install_vendor(d, printer_cfg)
    w(os.path.join(d, "custom_settings.cfg"), CUSTOM)
    w(os.path.join(d, "klipper-macros-qd", "gcode_macro.cfg"), MACRO)
    w(os.path.join(d, "KAMPsrc", "KAMP_Settings.cfg"), KAMP)
    if not os.path.lexists(os.path.join(d, "KAMP")):
        os.symlink(os.path.join(d, "KAMPsrc"), os.path.join(d, "KAMP"))


def fresh_env(root):
    home = os.path.join(root, "home")
    os.makedirs(home, exist_ok=True)
    env = dict(os.environ)
    env.update(HOME=home, GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t",
               GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t", Q2_MOONRAKER="http://127.0.0.1:1",
               Q2_MIRROR=os.path.join(root, "mirror.git"))
    for k in ("GIT_DIR", "GIT_WORK_TREE", "XDG_CONFIG_HOME"):
        env.pop(k, None)
    return env


FAILED = []


def check(label, cond, detail=""):
    print(("  PASS  " if cond else "  FAIL  ") + label +
          ("" if cond else "   <-- " + str(detail)))
    if not cond:
        FAILED.append(label)
    return bool(cond)


def main():
    root = tempfile.mkdtemp(prefix="q2test-")
    env = fresh_env(root)
    origin = os.path.join(root, "origin.git")
    cfg = os.path.join(root, "printer_data", "config")
    env["Q2_CONFIG_DIR"] = cfg
    env["Q2_REMOTE"] = "file://" + origin

    print("\n=== bootstrap: printer as it is today ===")
    sh("git init -q --bare %s" % origin, env)
    install_mine(cfg, my_edits(STOCK_V1) + SAVE_TAIL)
    sh("git init -q -b live . && git remote add origin file://%s" % origin, env,
       cwd=cfg)
    print(sh("%s setup" % TOOL, env, cwd=cfg)[1].strip())
    print(sh("%s save -m 'baseline before update' --push" % TOOL, env,
             cwd=cfg)[1].strip())

    print("\n=== C: first update after adopting q2cfg (no stock snapshot) ===")
    shutil.rmtree(cfg)
    install_vendor(cfg, STOCK_V2, stub_custom=True,
                   new_file=["ai_func_manager2.conf"])
    rc, out = sh("%s restore -v 01.03.04.01 -y --no-push --no-restart" % TOOL, env,
                 cwd=cfg)
    print(out.strip())
    txt = r(os.path.join(cfg, "printer.cfg"))
    check("adopt run exits 0", rc == 0)
    check("your config restored", "probe_count: 6,6" in txt)
    check("SAVE_CONFIG kept", "pid_kp = 29.668" in txt)
    check("your custom_settings.cfg kept",
          "my macros by x2o" in r(os.path.join(cfg, "custom_settings.cfg")))
    check("vendor stub did not replace it",
          "STOCKJUNK" not in r(os.path.join(cfg, "custom_settings.cfg")))
    diffp = os.path.join(cfg, ".q2cfg", "firmware-01.03.04.01.diff")
    check("firmware diff written for review", os.path.isfile(diffp))
    check("diff shows the vendor change",
          os.path.isfile(diffp) and "check_gain_time: 30" in r(diffp))
    check("stock snapshot recorded",
          "stock/01.03.04.01" in sh("git tag -l", env, cwd=cfg)[1])
    check("vendor file added by the update is installed",
          os.path.isfile(os.path.join(cfg, "ai_func_manager2.conf")))
    check("local mirror got the snapshot",
          os.path.isdir(env["Q2_MIRROR"]) and
          "stock/01.03.04.01" in sh("git --git-dir=%s tag -l" % env["Q2_MIRROR"],
                                    env)[1])

    print("\n  (user reads that diff once and ports the vendor changes)")
    w(os.path.join(cfg, "printer.cfg"), my_edits(STOCK_V2) + SAVE_TAIL)
    print(sh("%s save -m 'ported 01.03.04.01 vendor changes'" % TOOL, env,
             cwd=cfg)[1].strip())

    print("\n=== A: 01.03.05.01 - vendor touched only lines you never edited ===")
    shutil.rmtree(cfg)
    install_vendor(cfg, STOCK_V3,
                   new_file=["ai_func_manager2.conf", "gadget.conf"])
    rc, out = sh("%s restore -v 01.03.05.01 -y --no-push --no-restart" % TOOL, env,
                 cwd=cfg)
    print(out.strip())
    txt = r(os.path.join(cfg, "printer.cfg"))
    check("merge exits 0", rc == 0)
    check("earlier vendor change kept (30)", "check_gain_time: 30" in txt)
    check("vendor change applied (hysteresis: 8)", "hysteresis: 8" in txt)
    check("vendor section applied (force_move)", "[force_move]" in txt)
    check("your probe_count kept", "probe_count: 6,6" in txt)
    check("your algorithm kept", "algorithm: lagrange#bicubic" in txt)
    check("your commented pin kept", "# [smart_output_pin polar_cooler]" in txt)
    check("SAVE_CONFIG tail preserved", "pid_kp = 29.668" in txt)
    check("no conflict markers", "<<<<<<<" not in txt)
    check("new vendor file added by the merge",
          os.path.isfile(os.path.join(cfg, "gadget.conf")))
    check("earlier new vendor file still there",
          os.path.isfile(os.path.join(cfg, "ai_func_manager2.conf")))
    check("MCU_ID.cfg kept", os.path.isfile(os.path.join(cfg, "MCU_ID.cfg")))
    check("KAMP symlink kept", os.path.islink(os.path.join(cfg, "KAMP")))
    check("custom macros kept",
          os.path.isfile(os.path.join(cfg, "klipper-macros-qd", "gcode_macro.cfg")))
    check("merge commit in history",
          "merge firmware 01.03.05.01" in sh("git log -1 --pretty=%s", env,
                                             cwd=cfg)[1])

    print("\n=== B: 01.03.06.01 - vendor bumped the line you edited ===")
    shutil.rmtree(cfg)
    install_vendor(cfg, STOCK_V4)
    rc, out = sh("%s restore -v 01.03.06.01 -y --no-push --no-restart" % TOOL, env,
                 cwd=cfg, ok=False)
    print(out.strip())
    txt = r(os.path.join(cfg, "printer.cfg"))
    check("merge stops with exit 3", rc == 3, "rc=%s" % rc)
    check("conflict marker present", "<<<<<<<" in txt)
    check("both sides visible",
          "probe_count: 9,9" in txt and "probe_count: 6,6" in txt)
    check("SAVE_CONFIG still intact", "pid_kp = 29.668" in txt)
    check("file listed unmerged",
          "printer.cfg" in sh("git diff --name-only --diff-filter=U", env,
                              cwd=cfg)[1])
    check("unrelated vendor change already merged", "hysteresis: 8" in txt)

    print("\n  (user resolves: keep 6,6 + lagrange)")
    tail = txt[txt.find("#*# <---------------------- SAVE_CONFIG"):]
    w(os.path.join(cfg, "printer.cfg"), my_edits(STOCK_V4) + tail)
    sh("git add printer.cfg && git commit --no-edit -q", env, cwd=cfg)
    check("resolution committed on the merge",
          "merge firmware 01.03.06.01" in sh("git log -1 --pretty=%s", env,
                                             cwd=cfg)[1])
    check("no markers left", "<<<<<<<" not in r(os.path.join(cfg, "printer.cfg")))

    print("\n=== D: hygiene ===")
    st = sh("git status --porcelain", env, cwd=cfg)[1].strip()
    check("working tree clean", st == "", st)
    check("CRLF preserved in custom_settings.cfg",
          "\r\n" in r(os.path.join(cfg, "custom_settings.cfg")))
    blob = subprocess.run(["git", "cat-file", "-p", "live:custom_settings.cfg"],
                          capture_output=True, env=env, cwd=cfg).stdout
    check("CRLF preserved in the git blob", b"\r\n" in blob)
    check("printer.cfg not CRLF-mangled",
          "\r\n" not in r(os.path.join(cfg, "printer.cfg")))
    before = r(os.path.join(cfg, "printer.cfg"))
    rc, out = sh("%s restore -v 01.03.07.01 --dry-run -y" % TOOL, env, cwd=cfg,
                 ok=False)
    check("dry run leaves the config untouched",
          r(os.path.join(cfg, "printer.cfg")) == before, "rc=%s" % rc)
    rc, out = sh("%s doctor" % TOOL, env, cwd=cfg, ok=False)
    print("\n".join("      " + l for l in out.strip().splitlines()))
    fails = [l.strip() for l in out.splitlines() if l.strip().endswith("FAIL") or
             " FAIL " in l]
    check("doctor flags only the fake Moonraker URL",
          len(fails) == 1 and "Moonraker" in fails[0], fails)

    print("\n=== E: the update reimages the whole config dir, tool included ===")
    origin3 = os.path.join(root, "origin3.git")
    home3 = os.path.join(root, "rd3", "home")
    cfg3 = os.path.join(root, "rd3", "config")
    os.makedirs(home3, exist_ok=True)
    env3 = dict(env, HOME=home3, Q2_CONFIG_DIR=cfg3,
                Q2_REMOTE="file://" + origin3, Q2_BIN=os.path.join(home3, "bin"))
    sh("git init -q --bare %s" % origin3, env3)
    install_mine(cfg3, my_edits(STOCK_V1) + SAVE_TAIL)
    # the naive install: tool copied INSIDE the config dir
    sh("mkdir -p %s/bin && cp %s %s/bin/ && cp %s %s/bin/"
       % (cfg3, TOOL, cfg3, DRIVER, cfg3), env3)
    sh("git init -q -b live . && git remote add origin file://%s" % origin3, env3,
       cwd=cfg3)
    print(sh("%s/bin/q2cfg setup" % cfg3, env3, cwd=cfg3)[1].strip())
    check("setup copies the tool out of the config dir",
          os.path.isfile(os.path.join(env3["Q2_BIN"], "q2cfg")))
    check("merge driver installed beside it",
          os.path.isfile(os.path.join(env3["Q2_BIN"], "q2-merge-printer.cfg")))
    sh("%s/bin/q2cfg save -m base --push" % cfg3, env3, cwd=cfg3)
    # firmware reimages the ENTIRE dir: .git, bin/, everything
    shutil.rmtree(cfg3)
    install_vendor(cfg3, STOCK_V2)
    rc, out = sh("%s restore -v 01.03.08.00 -y --no-restart"
                 % os.path.join(env3["Q2_BIN"], "q2cfg"), env3, cwd=home3, ok=False)
    print(out.strip())
    check("installed tool survives the wipe",
          os.path.isfile(os.path.join(env3["Q2_BIN"], "q2cfg")))
    check("restore works from ~/bin after the wipe", rc == 0, "rc=%s" % rc)
    check("config restored after the wipe",
          "probe_count: 6,6" in r(os.path.join(cfg3, "printer.cfg")))

    print("\n=== F: full reimage - no tool, no ~/bin, only GitHub left ===")
    shutil.rmtree(os.path.join(root, "rd3"))
    home4 = os.path.join(root, "rd4", "home")
    cfg4 = os.path.join(root, "rd4", "config")
    os.makedirs(home4, exist_ok=True)
    env4 = dict(env, HOME=home4, Q2_CONFIG_DIR=cfg4,
                Q2_REMOTE="file://" + origin3, Q2_BIN=os.path.join(home4, "bin"))
    install_vendor(cfg4, STOCK_V2)           # fresh image, stock config only
    boot = os.path.join(root, "boot")
    sh("git --git-dir=%s symbolic-ref HEAD refs/heads/live" % origin3, env4)
    sh("git clone -q -b live %s %s" % (origin3, boot), env4, cwd=root)
    check("clone carries the tooling", os.path.isfile(os.path.join(boot, "bin",
                                                                  "q2cfg")))
    rc, out = sh("%s/bin/q2cfg restore -v 01.03.09.00 -y --no-push --no-restart"
                 % boot, env4, cwd=home4, ok=False)
    print(out.strip())
    check("bootstrap from a plain clone works", rc == 0, "rc=%s" % rc)
    check("config restored after a full reimage",
          "probe_count: 6,6" in r(os.path.join(cfg4, "printer.cfg")))
    check("tool self-installs to ~/bin for next time",
          os.path.isfile(os.path.join(env4["Q2_BIN"], "q2cfg")))

    print("\n=== G: vendor ships CRLF, the printer's copy is LF ===")
    origin5 = os.path.join(root, "origin5.git")
    home5 = os.path.join(root, "rd5", "home")
    cfg5 = os.path.join(root, "rd5", "config")
    vend = os.path.join(root, "rd5", "vendor")
    os.makedirs(home5, exist_ok=True)
    env5 = dict(env, HOME=home5, Q2_CONFIG_DIR=cfg5,
                Q2_REMOTE="file://" + origin5, Q2_BIN=os.path.join(home5, "bin"))

    def crlf(t):
        return t.replace("\n", "\r\n")

    v1 = {"printer.cfg": crlf(STOCK_V1), "box.cfg": crlf("[box485]\nbaud: 115200\n")}
    v2 = {"printer.cfg": crlf(STOCK_V1.replace("hysteresis: 5", "hysteresis: 9")),
          "box.cfg": crlf("[box485]\nbaud: 115200\naddress_start: 1\n")}
    sh("git init -q --bare %s" % origin5, env5)
    os.makedirs(cfg5, exist_ok=True)
    for n, t in v1.items():                     # vendor v1 -> stock baseline
        w(os.path.join(vend, n), t)
    # live: same content, hand-edited to LF, plus his edits and a calibration tail
    w(os.path.join(cfg5, "printer.cfg"),
      my_edits(STOCK_V1).replace("\n", "\n") + SAVE_TAIL)
    w(os.path.join(cfg5, "box.cfg"), "[box485]\nbaud: 115200\n")
    sh("git init -q -b live . && git remote add origin file://%s" % origin5, env5,
       cwd=cfg5)
    sh("%s setup" % TOOL, env5, cwd=cfg5)
    sh("%s save -m base --push" % TOOL, env5, cwd=cfg5)
    sh("%s stock-import -v v1 --from %s -y" % (TOOL, vend), env5, cwd=cfg5)
    check("stock baseline imported from a CRLF vendor tree",
          "stock/v1" in sh("git tag -l", env5, cwd=cfg5)[1])

    shutil.rmtree(cfg5)                         # firmware overwrites with CRLF files
    os.makedirs(cfg5)
    for n, t in v2.items():
        w(os.path.join(cfg5, n), t)
    rc, out = sh("%s restore -v v2 -y --no-push --no-restart" % TOOL, env5,
                 cwd=cfg5, ok=False)
    print(out.strip()[-800:])
    txt = r(os.path.join(cfg5, "printer.cfg"))
    box = r(os.path.join(cfg5, "box.cfg"))
    check("CRLF-vs-LF merge exits 0 (no phantom conflicts)", rc == 0, "rc=%s" % rc)
    check("vendor change from v2 applied", "hysteresis: 9" in txt)
    check("his bed_mesh edit survived", "probe_count: 6,6" in txt)
    check("SAVE_CONFIG tail kept", "pid_kp = 29.668" in txt)
    check("no conflict markers", "<<<<<<<" not in txt)
    check("result keeps his LF style", "\r\n" not in txt)
    check("box.cfg vendor change applied too",
          "address_start: 1" in box and "baud: 115200" in box)

    print("\n" + ("ALL TESTS PASSED" if not FAILED else
                  "FAILED: " + "; ".join(FAILED)))
    print("workdir: %s" % root)
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(main())
