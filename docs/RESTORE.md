# Restoring your Q2 config after a firmware update

A Qidi update replaces `/home/qidi/printer_data/config` wholesale: your macros,
`MCU_ID.cfg`, the KAMP include and every tweak inside `printer.cfg` are gone, and you
get a stock tree back. `q2cfg` turns that into one command by keeping the vendor's
own files in git as well as yours, so the update is a **3-way merge** instead of a
copy-paste session.

> [!important] Nothing that matters lives inside the config dir
> The tooling, the git mirror and the backups live in `/home/qidi`, **not** in
> `printer_data/config`, exactly because the update wipes that dir. The config only
> has to survive in GitHub (`live` branch) — `restore` re-clones it.

---

## 1. The model

```
stock/01.03.03.01   pristine vendor files, exactly as shipped     ← "upstream"
stock/01.03.04.01
stock/01.03.05.00
        │
        └──►  live     your config = stock + your edits            ← what runs on the printer
```

* `stock/<version>` tags are recorded automatically every time you run `restore`.
  They give git the third input a merge needs (base / yours / firmware).
* `live` is the branch the printer's config dir sits on.
* Vendor changes flow in; your changes stay; only lines **both** sides touched
  conflict.

Two things are handled outside plain git:

| File | Problem | Handling |
| --- | --- | --- |
| `printer.cfg` | vendor-owned, you edit 3 lines, and Klipper appends a ~100-line `SAVE_CONFIG` block every time you calibrate | custom merge driver: merges the body 3-way, re-appends **your** calibration tail verbatim |
| `saved_variables.cfg`, `custom_settings.cfg`, `MCU_ID.cfg`, `klipper-macros-qd/` | purely yours; state files churn constantly | your copy wins, even if the firmware ships or deletes one |

Everything else (`box.cfg`, `timelapse.cfg`, `crowsnest.conf`, `moonraker.conf`, new
vendor files) merges normally.

---

## 2. What survives what

| The update destroys | Still there afterwards | Next command |
| --- | --- | --- |
| `printer_data/config` (files, `.git`, the copy of the tool inside it) | `~/bin/q2cfg`, `~/q2cfg-mirror.git`, `~/q2cfg-backups/`, GitHub | `q2cfg restore -v <ver>` |
| the whole `/home/qidi` (full OS image) | GitHub only | clone + restore (§3b) |

The tool installs **outside** the config dir. The repo also carries a copy at
`bin/q2cfg` so a full reimage has something to bootstrap from, and `restore` copies
the repo's version over `~/bin/q2cfg` on the way out, so the two never drift.

---

## 3a. One-time install

```bash
# from your PC, inside your q2-config checkout
scp -r bin docs tests qidi@<printer-ip>:/home/qidi/printer_data/config/

# on the printer
ssh qidi@<printer-ip>
cd ~/printer_data/config
chmod +x bin/q2cfg bin/q2-merge-printer.cfg
bin/q2cfg setup            # installs itself to ~/bin, writes .gitattributes, wires drivers
~/bin/q2cfg save -m "add q2cfg restore tooling"
~/bin/q2cfg push           # needs write access, see below
```

`setup` notices it is running from inside the config dir and moves it out:

```
-> the tool lives inside /home/qidi/printer_data/config, which a firmware update wipes.
-> installed: /home/qidi/bin/q2cfg, /home/qidi/bin/q2-merge-printer.cfg
   use  /home/qidi/bin/q2cfg restore  after each update
```

`install` is idempotent (`q2cfg install --from-repo` re-syncs from the repo copy), and
it adds `~/bin` to `PATH` in `~/.bashrc`. From then on it is just **`q2cfg`**.

### Write access from the printer (deploy key)

`restore` pushes the merged result back to GitHub:

```bash
ssh qidi@<printer-ip> 'ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_q2cfg && cat ~/.ssh/id_q2cfg.pub'
```

Paste it into **GitHub → x2o/q2-config → Settings → Deploy keys → Add deploy key →
Allow write access**, then:

```bash
cat >> ~/.ssh/config <<'EOF'
Host github.com
  IdentityFile ~/.ssh/id_q2cfg
  IdentitiesOnly yes
EOF
git -C ~/printer_data/config remote set-url origin git@github.com:x2o/q2-config.git
```

No key? Everything still works — the merge is committed locally and into
`~/q2cfg-mirror.git`, and you push from your PC later.

---

## 3b. Bootstrap after a full reimage (no tool, no `~/bin`)

The repo carries the tool, so GitHub alone is enough:

```bash
ssh qidi@<printer-ip>
git clone -b live https://github.com/x2o/q2-config.git /tmp/q2boot
chmod +x /tmp/q2boot/bin/q2cfg
/tmp/q2boot/bin/q2cfg restore -v <new-version>
```

`restore` re-installs `~/bin/q2cfg` from that clone on the way out, and rebuilds
`~/q2cfg-mirror.git` from the next run's push. If the image also took `~/.ssh`, re-add
the deploy key (one push, no retry storm).

---

## 4. Every firmware update, from now on

```bash
# 1. BEFORE flashing
ssh qidi@<printer-ip> 'cd ~/printer_data/config && q2cfg preflight'

# 2. run the Qidi update as usual (screen / USB / QDC package)

# 3. after it reboots - the tool is outside the wiped dir, so this just works
ssh qidi@<printer-ip> 'q2cfg restore -v 01.03.05.01'

# 4. if it printed "nothing left to resolve", you are done.
#    If it printed conflicts: fix them, then
ssh qidi@<printer-ip> 'cd ~/printer_data/config && git add -A && git commit --no-edit && q2cfg push'

# 5. sanity
ssh qidi@<printer-ip> 'q2cfg doctor'
```

`preflight` = commit + push + refresh the local mirror + write
`~/q2cfg-backups/config-<timestamp>.tar.gz`.
`restore` = snapshot the freshly installed vendor tree as `stock/<version>`, reinstall
your config, 3-way merge, push, restart Klipper through Moonraker and wait for `ready`,
then restart the `moonraker` service (~20 s) so the restored `moonraker.conf` (its
`[include]`s and `update_manager` sections) is actually parsed.
`-v` is optional; it falls back to a `version` file in the config dir, then to a
timestamp.

Flags: `--dry-run` (whole merge in a throwaway copy, changes nothing), `--no-restart`,
`--no-push`, `-y` (no prompts).

---

## 5. The first run is different (it adopts)

There is no vendor baseline in git yet, so there is nothing to 3-way merge against.
On the first run `restore`:

* restores your config from `live`,
* records the new vendor tree as `stock/<version>`,
* keeps any **new files** that release shipped,
* writes the firmware-vs-yours diff to `.q2cfg/firmware-<version>.diff` and joins the
  histories so the next update merges normally.

Spend five minutes on that diff once (usually `printer.cfg` only) and port whatever
the vendor changed in sections you own. After that, updates are automatic.

If you can lay hands on a pristine vendor tree (extracted QDC update package, or the
config dir right after an update but before you touch it), skip the manual step:

```bash
q2cfg stock-import -v 01.03.04.01 --from /path/to/pristine/vendor/config
```

---

## 6. Resolving a conflict

Real output from a rehearsal against this repo, where the firmware bumped the
`bed_mesh` line you had changed (`printer.cfg:525`):

```
<<<<<<< yours (printer.cfg)
probe_count:6,6
algorithm:lagrange#bicubic
#bicubic_tension:0.2
=======
probe_count:9,9
algorithm:bicubic
bicubic_tension:0.2
>>>>>>> firmware (new)
```

Keep your block (or take the vendor's count with your algorithm), delete the markers,
then `git add -A && git commit --no-edit`. The `SAVE_CONFIG` tail below the marker is
untouched — the driver already restored it.

Typical conflicts are whitespace-only: your `printer.cfg` has trailing spaces and
reordered comments, so a vendor edit on one of those lines reads as an overlap.
`git diff --ignore-all-space stock/<ver> live -- printer.cfg` shows what really
differs.

Line endings are handled for you: the vendor ships `printer.cfg` and `box.cfg` with
CRLF while a hand-edited copy on the printer is LF, so the merge driver normalises to
LF before comparing and re-applies your style afterwards. Without that, every line
would look changed and the whole file would conflict.

---

## 7. Optional: keep the printer in sync with GitHub

Add to `moonraker.conf` (it is tracked, so `restore` brings it back):

```ini
[update_manager q2-config]
type: git_repo
path: /home/qidi/printer_data/config
origin: https://github.com/x2o/q2-config.git
primary_branch: live
managed_services: klipper
refresh_interval: 168
```

Fluidd then shows an "update available" chip whenever you push a new commit, and the
update button does a fast-forward pull + Klipper restart. It will not resolve
conflicts — those still come over SSH.

---

## 8. Recovery

| What | Where |
| --- | --- |
| Full history, survives the wipe | `~/q2cfg-mirror.git` → `git clone ~/q2cfg-mirror.git /tmp/recover` |
| Pre-update tarball | `~/q2cfg-backups/config-*.tar.gz` |
| Last state of the worktree | `cd ~/printer_data/config && git reflog` |
| Vendor files of any release | `git show stock/01.03.05.00:printer.cfg` |
| The tool itself | `~/bin/q2cfg`, or `bin/q2cfg` in the repo |

To back out a bad restore before pushing:

```bash
cd ~/printer_data/config
git reset --hard ORIG_HEAD          # drop the merge
q2cfg restore -v <version>          # try again
```

---

## 8b. User-installed extras (KAMP, fluidd client cfg)

The firmware package only ships and overwrites its own files. Two things your
`printer.cfg` can depend on are **user-installed** and would not come back from a
reimage:

| extra | why it matters |
| --- | --- |
| `~/Klipper-Adaptive-Meshing-Purging/Configuration` (incl. `KAMP_Settings.cfg`, `Adaptive_Meshing.cfg`, `Line_Purge.cfg`, `Voron_Purge.cfg`, `Smart_Park.cfg`) | `[include ./KAMP/KAMP_Settings.cfg]` is load-bearing — without it Klipper refuses to start. Yours is modified vs upstream (Qidi-specific tweaks), so a re-clone of KAMP is not equivalent. |
| `~/fluidd-config/client.cfg` | target of the tracked `fluidd.cfg` symlink (not currently included by `printer.cfg`, kept so the symlink is not dangling) |

Both are stored under `extras/` in this repo and put back automatically:

```bash
q2cfg extras          # restore whatever is missing, never overwrites
q2cfg extras --dry-run
```

`q2cfg restore` runs the same check after every merge, so a full reimage is covered
by the same one command as a config-wipe.

What the Qidi update itself replaces (from the firmware `.deb` contents):
`printer.cfg`, `box.cfg`, `crowsnest.conf`, `drying.conf`,
`klipper-macros-qd/{KAMP_Settings.cfg,gcode_macro.cfg}`, `moonraker.conf`,
`officiall_filas_list.cfg`, `saved_variables.cfg.bak`, `timelapse.cfg`.
Yours that it leaves alone: `custom_settings.cfg`, `MCU_ID.cfg`,
`saved_variables.cfg`, `octoeverywhere*.cfg`, the `KAMP` and `fluidd.cfg` symlinks.

---

## 9. Command reference

| Command | What it does |
| --- | --- |
| `q2cfg install [--from-repo]` | copy tool + merge driver to `~/bin`, put `~/bin` on `PATH` |
| `q2cfg setup` | one-time: `.gitattributes`, `.gitignore`, merge drivers, git identity; installs itself out of the config dir |
| `q2cfg preflight` | commit + push + mirror + tarball, before flashing |
| `q2cfg restore [-v VER]` | after flashing: snapshot vendor tree, merge into `live`, push, restart Klipper + Moonraker |
| `q2cfg save -m MSG [--push]` | commit the config dir |
| `q2cfg push` | push `live` + `stock/*` tags |
| `q2cfg status` | branch, tags, dirty files, Klipper state |
| `q2cfg doctor` | verify drivers, refs, includes, `SAVE_CONFIG`, Moonraker |
| `q2cfg extras` | put back KAMP Configuration + fluidd `client.cfg` if missing |
| `q2cfg diff-stock [-v VER]` | what a release changed vs your config |
| `q2cfg stock-import -v VER --from DIR` | record a pristine vendor tree by hand |

Environment overrides: `Q2_CONFIG_DIR`, `Q2_REMOTE`, `Q2_MOONRAKER`, `Q2_MIRROR`,
`Q2_BACKUPS`, `Q2_BIN` (install dir), `Q2_MERGE_DRIVER`.

---

## 10. Tests

```bash
python3 tests/test_restore.py    # fake printer: adopt, clean merge, conflict, hygiene,
                                 # config-dir wipe with the tool inside it, full reimage
bash    tests/rehearsal_real.sh  # same flow against a clone of this repo's real files
```
