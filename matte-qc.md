# Matte QC

Matte QC reads a finished matte sequence (EXR, PNG or TIFF) and lists the frames a person should look at, with the reason and the place in the frame. It works on mattes from any tool. It uses no AI model and no GPU.

**Users:** roto artists and compositors working in Nuke on Windows.

**Out of scope for version 1:** fixing mattes, judging hair quality, checking that the right person was selected, comparing with the plate.

## Current state

- [ ] Step 1: project set-up (confirm the tests pass on this machine)
- [ ] Step 2: run on one real matte
- [ ] Step 3: answer key from real shots (`labels.csv` has its header; a person fills it in)
- [ ] Step 4: set the limits on real footage (`score.py` is written; needs step 3)
- [ ] Step 5: HTML report (written; someone new to it must try it)
- [x] Step 6: several people, accepted flags
- [ ] Step 7: Nuke button (written; try it in Nuke by hand)
- [ ] Step 8: connect the four matte tools (after step 4, so untuned limits don't hold up four tools)
- [ ] Step 9: CI (runs on every push; see that a broken check turns it red)
- [ ] Step 10: release 0.1.0

Tick a step only when its "Done when" test has passed. Update this list at the end of each session.

## Commands

```powershell
# set up (once)
uv venv --python 3.11
uv pip install numpy opencv-python-headless "OpenEXR>=3.3" pytest

# test: 38 tests, all must pass (the panel test is skipped without PySide6)
.venv\Scripts\python.exe -m pytest -q

# run
.venv\Scripts\python.exe matteqc.py "D:/shots/sh010/matte/matte.%04d.exr" --first 1001 --last 1100 --out qc
```

`--channel` picks the matte channel (default `A`). Known names:

| Tool | Files | Channel |
| --- | --- | --- |
| ST-ROTO | EXR | `A` combined, `<object>.A` per object |
| ST-MATTE_ANYTHING | EXR, `matte/matte.%04d.exr` | `A` for everyone, `matte.<name>` per person |
| MAGIC-ROTO | PNG, `alpha_%05d_.png` | not needed |

`--channel all` checks every matte layer. Nuke's names work too (`anna.alpha` for `anna.A`). A wrong channel name prints the names in the file and exits with 3.

## Files

| File | Job |
| --- | --- |
| `matteqc.py` | All checks and the command line |
| `test_matteqc.py` | Drawn walking figure with planted faults, clean shots, an EXR command-line test |
| `test_features.py` | Set-up mistakes, cropped EXRs, layers, accepted flags, report, scoring |
| `labels.csv`, `score.py` | Steps 3 and 4. `score.py` explains `shots.csv` and `split.csv` at its top |
| `report.py` | Step 5: `qc.json` to one HTML file |
| `nuke/` | Step 7: the menu item and the panel |
| `test_nuke.py`, `nuke_check.py` | The panel with a stand-in for Nuke, and in a real Nuke |

In `matteqc.py`:

- `T`: every limit, in one table. Never put a limit anywhere else.
- `read_alpha(path, channel)`: one alpha image, 0 to 1.
- `shift_between(ref, cur)`: the whole-pixel move that lines two mattes up.
- `biggest(mask)`: largest connected region and its box.
- `analyse(frames, load, t=T)`: runs every check. `load(frame)` returns one alpha image, so other tools can call it without writing files. Keep this interface stable.
- `to_display(...)`: puts a cropped EXR back in its full frame.
- `main(argv)`: writes `qc.json`, `qc.csv` and `report.html`. Reads `accepted.json` from the same folder.

**Exit codes:** 0 clean, 1 CHECK only, 2 at least one FAIL, 3 could not run.

**A flag:** `{"frame", "level", "check", "value", "note", "box"}`. `main` adds `layer`, and `accepted` (`by`, `why`) where a person accepted it. `box` is `[x, y, width, height]` in full-size pixels, or null.

## Checks and starting limits

FAIL means do not deliver the frame as it is. CHECK means look at it.

| Check | Level | Limit |
| --- | --- | --- |
| `unreadable`, `size`, `nan`, `range`, `empty` | FAIL | any |
| `lost part`, `extra part` | FAIL | 5% of the object |
| `area` | CHECK | 12% against the median of nearby frames |
| `hole` | CHECK | 0.2% of the object |
| `island` | CHECK | 0.1% of the object |
| `grey core` | CHECK | 2% of the solid interior |
| `chatter` | CHECK | 1.8 x the shot's normal and at least 0.5 px at the 480 px check size |

These were set on 10 drawn shots. On 20 new drawn shots nothing planted was missed, and 8 of 1,600 clean frames were flagged by mistake. **They have never been tested on real footage.** Say so wherever results are quoted.

## Rules

1. **Compare with a window, not the next frame.** Inside a fault lasting several frames, each middle frame looks like its neighbours.
2. **A lost part needs two signs:** a region is missing and the total area drops. Without the second, swinging limbs raise false alarms.
3. **Never weaken a test or change a limit just to make a test pass.** Find the cause, or ask.
4. **For every change to a check,** report faults missed and clean frames flagged, before and after.
5. **Never tune on the held-out shots** (step 4). Run them once, at the end.
6. **Never commit footage,** mattes or frames from real shots. Commit only labels, numbers and drawn shapes. Add `.venv/`, `qc/`, `shots/`, `*.exr`, `*.tif`, `*.png` to `.gitignore`.
7. **Never write to the input folder's mattes.** The tool only reads them.
8. **No new dependency** without asking. No model weights and no network calls.
9. Keep a 4K frame near 0.1 s on a CPU. Say if a change makes it slower.
10. Ask before pushing, publishing or editing any other repository.

## Steps

Work on one step at a time. Show the result of its "Done when" test, then stop.

### Step 2. Run on one real matte

1. Ask for the path, frame range and tool. Use a whole shot of at least 25 frames.
2. Run the checker and list the flags as frame ranges.
3. Ask which flags were right, and record the answers.

**Done when:** `qc.json` and `qc.csv` exist and each flag is marked right or wrong.

### Step 3. Answer key

1. Collect SHOT-112 to SHOT-118 (289 frames) with both tiny and large SAM 2.1 mattes, plus a few from MAGIC-ROTO, ST-MATTE_ANYTHING and CorridorKey.
2. `labels.csv` has the columns `shot,model,first,last,fault`. One line per bad range. List clean shots too, with the fault `none`.
3. Known failure: SHOT-118 with the tiny model loses the man's shirt and trousers on frames 0 and 16-21.
4. The person labels the shots **before** seeing the checker's output. Do not fill in labels from its flags.

**Done when:** at least 10 shots are labelled, some of them clean.

### Step 4. Set the limits

1. Split by shot, about two thirds to tune and one third held out. Keep every matte of one shot on the same side. Save the split in a file.
2. Write `score.py`: per check, faults found, faults missed and clean frames flagged.
3. Change one limit in `T` at a time and rerun.
4. Run the held-out shots once and write the result in the README, good or bad.

Target: every lost part of three frames or more is found, and at most 5% of clean frames are flagged.

**Done when:** SHOT-118 tiny is flagged on 0 and 16-21, and the held-out result is in the README.

### Step 5. Report

1. `report.py` turns `qc.json` into one HTML file with embedded JPEGs and no outside links.
2. Top: pass, check or fail, then a strip with one coloured tick per frame.
3. Below: one row per **run** of bad frames ("16-21, lost part"), showing the frame before, the bad frame and the frame after, with `box` in red.

**Done when:** someone new to the tool can name the bad frames from the report alone.

### Step 6. Several people and accepted flags

1. `--channel all` runs once per matte layer and adds the layer name to each flag.
2. `accepted.json` per shot: frame range, check, layer, who accepted it and why. Accepted flags stay in the report, greyed out.
3. An acceptance ends when the matte file's size or date changes.

**Done when:** a two-person EXR gives separate results, and an accepted flag returns after a re-render.

### Step 7. Nuke button

1. Menu item **Matte QC > Check selected Read**. Take path, range and channel from the Read, and turn `####` into `%04d`.
2. Run `matteqc.py` in its own Python process. Install nothing into Nuke, and keep Nuke responsive.
3. List the flags in a panel. Clicking a row calls `nuke.frame(n)`.
4. Nuke Non-commercial allows Python only 10 nodes per session, and each look-up counts. Look the Read up once and reuse it.
5. Target Nuke 17.1 (Python 3.11, PySide6). Fall back to PySide2 for older versions.

**Done when:** in Nuke, you can select a Read, check it and jump to a bad frame. A person must confirm this by hand.

### Step 8. Connect the matte tools

These are separate repositories. Make each change on its own branch, and ask first.

| Tool | Run the check | On FAIL |
| --- | --- | --- |
| ST-ROTO (first) | After Track on the shapes drawn as masks, and after Render mattes | Add a `lost` review flag, because "Re-track flagged" ignores `check` |
| ST-MATTE_ANYTHING | After each shot in `worker/ma2_batch.py` and the queue | Mark the job "needs review" |
| CorridorKey for Nuke | After each job in `run_queue.bat` | Write the result to `status.json` |
| MAGIC-ROTO | After the PNGs are saved | Print the bad frames |

ST-ROTO first, because it should fix its open defect DEF-012. `area_jumps` in `src/st_roto/quality.py` compares only with the two neighbouring frames and skips the first and last.

**Done when:** a deliberately broken matte is caught by all four.

### Step 9. CI

1. GitHub Actions runs `pytest` on every push, on Windows and Linux.
2. Each real miss or false alarm that gets fixed adds a test, using a simplified drawn shape.

**Done when:** a push that breaks a check turns the build red.

### Step 10. Release 0.1.0

1. Licence: Apache-2.0, unless the owner decides otherwise.
2. README: a picture of a caught fault (drawn, not client footage), install, the table of checks, the held-out result, the known limits.
3. Tag as a pre-release.

**Done when:** one other person has run it on their own matte and reported what it got wrong.

## Known limits

- Good frames near a fault can be flagged: 17 of 600 on the 10 drawn shots with faults (false `lost part` or `extra part`). Look at this in step 4.
- A matte that is wrong in the same way on every frame passes, unless it is empty.
- A fault longer than about 12 frames starts to look normal. The same happens when only a few frames are checked.
- People entering, leaving or turning, fast zooms, rotations and scene cuts can cause false flags.
- A lost part may be missed if another area grows by the same amount.
- Fine hair is not judged.
