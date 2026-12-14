#!/usr/bin/env bash
# Real-data rehearsal against x2o's actual repo contents.
# 1. clone his repo, seed a plausible "vendor" baseline by reverting his known edits
# 2. simulate a firmware update that changes a line he never touched -> clean merge
# 3. simulate a firmware update that touches his bed_mesh lines -> conflict + tail kept
set -u
TOOL=/home/hermes/.hermes/cache/scratch/q2cfg-deliver/bin/q2cfg
ROOT=/tmp/q2real2
export HOME=$ROOT/home GIT_CONFIG_NOSYSTEM=1 GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t \
       GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
export Q2_CONFIG_DIR=$ROOT/config Q2_MOONRAKER=http://127.0.0.1:1 Q2_MIRROR=$ROOT/mirror.git
rm -rf "$ROOT"; mkdir -p "$HOME" "$ROOT/vendor1" "$ROOT/vendor2"
cd "$ROOT"

git clone -q https://github.com/x2o/q2-config.git config
git clone -q --bare https://github.com/x2o/q2-config.git origin.git
cd config && git remote set-url origin "file://$ROOT/origin.git" && cd ..

# ---- build a synthetic "vendor" tree: his files with his printer.cfg edits reverted,
# ---- SAVE_CONFIG block stripped
python3 - <<'EOF'
import os, shutil, re
ROOT = "/tmp/q2real2"
src, dst = ROOT + "/config", ROOT + "/vendor1"
shutil.copytree(src, dst, symlinks=True, dirs_exist_ok=True,
                ignore=shutil.ignore_patterns(".git"))
p = dst + "/printer.cfg"
d = open(p).read()
d = d.split("#*# <---------------------- SAVE_CONFIG")[0]          # vendor ships no tail
d = d.replace("probe_count:6,6", "probe_count:8,8")
d = d.replace("algorithm:lagrange#bicubic", "algorithm:bicubic")
d = d.replace("#bicubic_tension:0.2", "bicubic_tension:0.2")
d = d.replace("# [smart_output_pin polar_cooler]", "[smart_output_pin polar_cooler]")
open(p, "w").write(d)
# vendor2 = vendor1 with a change on a line he never edited + a new file
shutil.copytree(dst, ROOT + "/vendor2", symlinks=True, dirs_exist_ok=True)
v2 = ROOT + "/vendor2/printer.cfg"
d2 = open(v2).read()
assert "rotation_distance: 53.7" in d2
d2 = d2.replace("rotation_distance: 53.7", "rotation_distance: 54.1", 1)
open(v2, "w").write(d2)
open(ROOT + "/vendor2/ai_func_manager2.conf", "w").write("[ai_func_manager]\n")
# vendor3 = vendor2 but bumps the bed_mesh line he customized
shutil.copytree(ROOT + "/vendor2", ROOT + "/vendor3", symlinks=True, dirs_exist_ok=True)
v3 = ROOT + "/vendor3/printer.cfg"
d3 = open(v3).read().replace("probe_count:8,8", "probe_count:9,9")
open(v3, "w").write(d3)
print("vendor trees built: printer.cfg lines =",
      len(d2.splitlines()), "| his live printer.cfg lines =",
      len(open(src + "/printer.cfg").read().splitlines()))
EOF

cd config
echo "=== 1. setup + seed the vendor baseline ==="
$TOOL setup >/dev/null
$TOOL save -m "baseline before update" | tail -2
$TOOL push | tail -2
$TOOL stock-import -v synth-01.03.03.01 --from "$ROOT/vendor1" -y | tail -4

echo
echo "=== 2. firmware update that touches a line he never edited ==="
rm -rf "$ROOT/config"; cp -a "$ROOT/vendor2" "$ROOT/config"; cd "$ROOT/config"
$TOOL restore -v 01.03.05.00 -y --no-restart 2>&1 | grep -v '^-> also fetched' | tail -22
echo "--- assertions ---"
grep -c 'rotation_distance: 54.1' printer.cfg | sed 's/^/vendor change applied (expect 1): /'
grep -c 'probe_count:6,6' printer.cfg | sed 's/^/his probe_count kept (expect 1): /'
grep -c 'algorithm:lagrange#bicubic' printer.cfg | sed 's/^/his algorithm kept (expect 1): /'
grep -c 'SAVE_CONFIG' printer.cfg | sed 's/^/save_config marker (expect 1): /'
grep -c 'pid_kp = 29.668' printer.cfg | sed 's/^/his pid kept (expect 1): /'
test -f ai_func_manager2.conf && echo "new vendor file installed: yes"
grep -c '<<<<<<<' printer.cfg | sed 's/^/conflict markers (expect 0): /'

echo
echo "=== 3. firmware update that bumps his bed_mesh probe_count ==="
cp -a "$ROOT/config" "$ROOT/keep" >/dev/null 2>&1 || true
rm -rf "$ROOT/config"; cp -a "$ROOT/vendor3" "$ROOT/config"; cd "$ROOT/config"
$TOOL restore -v 01.03.06.00 -y --no-restart 2>&1 | grep -E 'kept your|conflict|markers|!!|printer.cfg' | head -8
echo "exit=$?"
grep -n '^<<<<<<<' printer.cfg | head -3
sed -n '/^<<<<<<</,/^>>>>>>>/p' printer.cfg | head -12
grep -c 'SAVE_CONFIG' printer.cfg | sed 's/^/save_config marker still there (expect 1): /'
