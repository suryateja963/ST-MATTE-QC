# Matte QC

Matte QC reads a finished matte sequence (EXR, PNG or TIFF) and lists the frames a person should look at, with the reason and the place in the frame. It works on mattes from any tool, from Nuke or the command line. It uses no AI model, no GPU and no network.

![Report for a drawn test figure: the legs are missing on frame 1001 and a red box shows where](docs/report.png)

*A drawn test figure, not real footage.*

> **Not yet tested on real footage.** The limits were set on drawn shapes, so expect false and missed flags. There is no held-out result yet.

## Install (Windows)

Needs [uv](https://docs.astral.sh/uv/). In PowerShell, in this folder:

```powershell
uv venv --python 3.11
uv pip install -r requirements.txt
```

For the Nuke button, add this line to `%USERPROFILE%\.nuke\init.py` with your own path, then restart Nuke. Nothing is installed into Nuke itself.

```python
nuke.pluginAddPath(r"C:/path/to/ST-MATTE-QC/nuke")
```

## In Nuke

1. Select a Read that holds a matte sequence.
2. Choose **Matte QC > Check selected Read**. The check runs outside Nuke, so you can keep working.
3. Click a row to go to that frame.
4. If a flag is fine, press **Accept** and say why. It stays in the list, greyed out, until that frame is rendered again.
5. **Open report** shows one page with pictures.

Results are kept in `MatteQC` in your user folder, never next to the mattes. Written for Nuke 17.1; older versions should work through PySide2 but are untested. It uses none of the 10 nodes that Nuke Non-commercial allows Python.

## Command line

```powershell
.venv\Scripts\python.exe matteqc.py "D:/shots/sh010/matte/matte.####.exr" --first 1001 --last 1100 --out qc
```

- `--channel matte.anna` checks one EXR channel, and `--channel all` checks every matte layer. The default is `A`.
- `--accept 16-21 --check "lost part" --by NAME --why "REASON"` accepts flags you have looked at.
- Writes `qc.json`, `qc.csv` and `report.html` to `--out`.
- Exit codes: 0 clean, 1 CHECK only, 2 at least one FAIL, 3 could not run.

## What it checks

FAIL means do not deliver the frame as it is. CHECK means look at it.

| Check | Level | Meaning |
| --- | --- | --- |
| `unreadable`, `size`, `nan`, `range`, `empty` | FAIL | The file is missing, damaged, a different size, has invalid values, or holds no matte |
| `lost part`, `extra part` | FAIL | A region of at least 5% of the object is gone or added |
| `area` | CHECK | The matte is over 12% bigger or smaller than in nearby frames |
| `hole` | CHECK | A new hole in a solid area |
| `island` | CHECK | A new detached bit |
| `grey core` | CHECK | The solid middle is see-through |
| `chatter` | CHECK | The edge jitters more than is normal for the shot |

## Known limits

- A matte that is wrong in the same way on every frame passes, unless it is empty.
- A fault longer than about 12 frames starts to look normal.
- Good frames close to a fault can be flagged too. On 10 drawn shots with faults, 17 of 600 good frames got a false `lost part` or `extra part`.
- People entering, leaving or turning, fast zooms, rotations and scene cuts can cause false flags.
- A lost part may be missed if another area grows by the same amount.
- Fine hair is not judged, nor whether the right person was selected.
- For EXRs, only the picture area is checked. Overscan is ignored.

## Tests

```powershell
uv pip install pytest
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe nuke_check.py "C:\Program Files\Nuke17.1v3\Nuke17.1.exe" --nc
```

The second test opens a second Nuke for about a minute and closes it again. Leave out `--nc` for a commercial licence.

The plan and the order of work are in [matte-qc.md](matte-qc.md). Licence: [Apache-2.0](LICENSE).
