"""matteqc: find the frames of a matte sequence that a person should look at.
Usage: python matteqc.py "shots/sh010/matte/alpha.%04d.exr" --first 1001 --last 1100 --out qc [--channel A | all]
Exit code: 0 = no flags, 1 = CHECK flags only, 2 = at least one FAIL, 3 = could not run.
Needs: numpy, opencv-python-headless, OpenEXR>=3.3. Thresholds are starting values: calibrate on your own shots.
"""
import argparse, csv, datetime, json, os, re, sys
import numpy as np
import cv2

T = {                      # one place for every threshold
    "window": 12,          # frames each side used as "normal" for this shot
    "area": 0.12,          # relative area change against the window median
    "part": 0.05,          # biggest missing / extra region, as a fraction of the object
    "hole": 0.002,         # new enclosed hole, as a fraction of the object
    "island": 0.001,       # new detached bit, as a fraction of the object
    "grey": 0.02,          # fraction of the solid core that is semi-transparent
    "chatter_ratio": 1.8,  # edge jitter against the shot's own median
    "chatter_min": 0.5,    # and never below this (pixels at the check size)
    "size": 480,           # long side used for region checks (pixels)
}


TOKEN = re.compile(r"%0?(\d*)d")
SETUP = 3                  # exit code for "could not run"


class SetupError(Exception):
    """The check could not run at all: bad path, channel or option. Never a comment on the matte."""


def clean_pattern(pattern):
    """Accept Nuke's #### as well as %04d, and insist on exactly one frame number."""
    p = re.sub(r"#+", lambda m: "%%0%dd" % len(m.group()), pattern)
    if len(TOKEN.findall(p)) != 1:
        raise SetupError("the path needs one frame number, written as %%04d or ####: %s" % pattern)
    return p


def frame_path(pattern, frame):
    return TOKEN.sub(lambda m: str(frame).zfill(int(m.group(1) or 0)), pattern)    # other % signs stay as they are


def plain(name):
    """Nuke says anna.alpha where the file says anna.A. Compare both the same way."""
    name = name.lower()
    return name[:-5] + "a" if name == "alpha" or name.endswith(".alpha") else name


def pick_channel(wanted, names):
    if wanted in names:
        return wanted
    same = [n for n in names if plain(n) == plain("A" if wanted == "rgba.alpha" else wanted)]
    if len(same) != 1:
        raise ValueError("no channel %r, found: %s" % (wanted, ", ".join(sorted(names))))
    return same[0]


def channel_names(path):
    """Channel names in an EXR, from the header only. Other formats have none to choose from."""
    if not path.lower().endswith(".exr"):
        return []
    import OpenEXR
    with OpenEXR.File(path, header_only=True) as f:
        return sorted({c.name for i in range(len(f.parts)) for c in f.header(i)["channels"]})


def matte_layers(names):
    """The channels that hold a matte: A, <object>.A and matte.<name>."""
    return [n for n in names if plain(n) == "a" or plain(n).endswith(".a") or n.lower().startswith("matte.")]


def to_display(px, data, display):
    """EXRs may store only the area around the person. Put it back in the full frame, with 0 outside."""
    (dx0, dy0), (dx1, dy1) = data
    (x0, y0), (x1, y1) = display
    if (dx0, dy0, dx1, dy1) == (x0, y0, x1, y1):
        return px
    full = np.zeros((y1 - y0 + 1, x1 - x0 + 1), np.float32)
    l, r, t, b = max(x0, dx0), min(x1, dx1), max(y0, dy0), min(y1, dy1)
    if l <= r and t <= b:
        full[t - y0:b - y0 + 1, l - x0:r - x0 + 1] = px[t - dy0:b - dy0 + 1, l - dx0:r - dx0 + 1]
    return full


def read_alpha(path, channel="A"):
    if path.lower().endswith(".exr"):
        import OpenEXR
        with OpenEXR.File(path, separate_channels=True) as f:
            where = {n: i for i in reversed(range(len(f.parts))) for n in f.channels(i)}
            name = pick_channel(channel, where)
            i = where[name]
            box = [[[int(v) for v in p] for p in f.header(i)[w]] for w in ("dataWindow", "displayWindow")]
            return to_display(np.asarray(f.channels(i)[name].pixels, np.float32), *box)
    im = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_UNCHANGED)      # imread fails on non-English Windows paths
    if im is None:
        raise ValueError("cannot read file")
    scale = float(np.iinfo(im.dtype).max) if im.dtype.kind == "u" else 1.0
    if im.ndim == 3:                                       # a fully solid alpha means the matte is in the colour
        im = im[..., 3] if im.shape[2] == 4 and im[..., 3].min() < scale else im[..., 0]
    return im.astype(np.float32) / scale


def small(a, size):
    s = size / float(max(a.shape))
    return a if s >= 1 else cv2.resize(a, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)


def shift_between(ref, cur):
    """Whole-pixel (dx, dy) that moves mask `ref` onto `cur` with the most overlap."""
    h, w = ref.shape
    F = np.fft.rfft2(cur, (2 * h, 2 * w)) * np.conj(np.fft.rfft2(ref, (2 * h, 2 * w)))
    y, x = np.unravel_index(np.argmax(np.fft.irfft2(F, (2 * h, 2 * w))), (2 * h, 2 * w))
    return (x - 2 * w if x >= w else x), (y - 2 * h if y >= h else y)


def biggest(mask):
    n, _, st, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    if n < 2:
        return 0, None
    i = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    return int(st[i, cv2.CC_STAT_AREA]), [int(v) for v in st[i, :4]]


def holes_and_islands(m):
    """Mask of enclosed holes, and the number of pixels outside the biggest piece."""
    n, lab, st, _ = cv2.connectedComponentsWithStats((~m).astype(np.uint8), connectivity=4)
    edge = set(np.unique(np.r_[lab[0], lab[-1], lab[:, 0], lab[:, -1]]))
    holes = np.isin(lab, [i for i in range(1, n) if i not in edge])
    return holes, int(m.sum()) - biggest(m)[0]


def analyse(frames, load, t=T):
    """frames: list of numbers; load(frame) -> float alpha. Returns [{frame, level, check, value, note, box}]."""
    flags, S, scale, shape = [], {}, {}, None

    def flag(f, level, check, value, note, box=None):
        flags.append(dict(frame=f, level=level, check=check, value=round(float(value), 4), note=note, box=box))

    for f in frames:                                              # pass 1: read once, keep small copies
        try:
            a = load(f)
        except Exception as e:
            flag(f, "FAIL", "unreadable", 0, str(e)); continue
        if shape is None:
            shape = a.shape
        elif a.shape != shape:
            flag(f, "FAIL", "size", 0, "%s, the shot is %s" % (a.shape, shape)); continue
        if not np.isfinite(a).all():
            flag(f, "FAIL", "nan", (~np.isfinite(a)).sum(), "NaN or infinite pixels"); a = np.nan_to_num(a, posinf=1, neginf=0)
        if a.min() < -1e-3 or a.max() > 1.001:
            flag(f, "FAIL", "range", a.max(), "alpha outside 0..1 (%.3f to %.3f)" % (a.min(), a.max()))
        S[f] = small(np.clip(a, 0, 1), t["size"]); scale[f] = max(a.shape) / float(max(S[f].shape))

    fs = sorted(S); M = {f: S[f] >= 0.5 for f in fs}; area = {f: int(M[f].sum()) for f in fs}
    HI = {f: holes_and_islands(M[f]) for f in fs}
    if fs and not any(area.values()):                              # no good neighbour to compare with, so say it here
        for f in fs:
            flag(f, "FAIL", "empty", 0, "matte is empty on every frame")
    k = np.ones((3, 3), np.uint8); chat, dist = {}, {}

    def D(f):                                                     # signed distance to the edge, sub-pixel near it
        if f not in dist:
            m = M[f].astype(np.uint8)
            d = cv2.distanceTransform(m, cv2.DIST_L2, 5) - cv2.distanceTransform(1 - m, cv2.DIST_L2, 5)
            dist[f] = np.clip(d - np.sign(d) * 0.5, -8, 8)
            for g in [g for g in dist if g < f - 3]:
                del dist[g]
        return dist[f]

    for i, f in enumerate(fs):
        near = [g for g in fs[max(0, i - t["window"]):i + t["window"] + 1] if g != f and area[g] > 0]
        if area[f] == 0:
            if near:
                flag(f, "FAIL", "empty", 0, "matte is empty, neighbours are not")
            continue
        if not near:
            continue
        med = float(np.median([area[g] for g in near])); n = float(area[f])
        if abs(n - med) / med > t["area"]:
            flag(f, "CHECK", "area", n / med - 1, "area %+.0f%% against the frames around it" % (100 * (n / med - 1)))
        # lost / extra part: line this frame up with the nearest frames of normal size, look for what is missing
        good = sorted((g for g in near if abs(area[g] - med) / med < 0.05), key=lambda g: abs(g - f))[:4]
        for name, sign in (("lost part", 1), ("extra part", -1)):
            if sign * (med - n) / med < t["part"]:        # a limb that only swung elsewhere keeps the area
                continue
            found = []
            for g in good:
                dx, dy = shift_between(M[g].astype(np.float32), M[f].astype(np.float32))
                r = cv2.warpAffine(M[g].astype(np.uint8), np.float32([[1, 0, dx], [0, 1, dy]]), M[f].shape[::-1]) > 0
                a_, b_ = (r, M[f]) if sign > 0 else (M[f], r)
                found.append(biggest(cv2.erode((a_ & ~b_).astype(np.uint8), k, iterations=2)))
            if found and min(p for p, _ in found) / med > t["part"]:   # every good frame must agree
                p, box = min(found, key=lambda x: x[0])
                flag(f, "FAIL", name, p / med, "%.0f%% of the object" % (100 * p / med), [int(v * scale[f]) for v in box])
        holes = HI[f][0]
        if holes.any() and good:                          # gaps between arm and body are fine: count a hole only
            solid = np.ones_like(holes)                   # where the lined-up good frames are solid
            for g in good:
                dx, dy = shift_between(M[g].astype(np.float32), M[f].astype(np.float32))
                e = cv2.erode(M[g].astype(np.uint8), k, iterations=3)
                solid &= cv2.warpAffine(e, np.float32([[1, 0, dx], [0, 1, dy]]), M[f].shape[::-1]) > 0
            p = float((holes & solid).sum())
            if p / med > t["hole"]:
                flag(f, "CHECK", "hole", p / med, "hole in a solid area, %.2f%% of the object" % (100 * p / med))
        extra = HI[f][1] - float(np.median([HI[g][1] for g in near]))
        if extra / med > t["island"]:
            flag(f, "CHECK", "island", extra / med, "new detached bit, %.2f%% of the object" % (100 * extra / med))
        core = cv2.erode(M[f].astype(np.uint8), k, iterations=6) > 0
        if core.any():
            grey = float((S[f][core] < 0.98).mean())
            if grey > t["grey"]:
                flag(f, "CHECK", "grey core", grey, "%.0f%% of the solid area is see-through" % (100 * grey))
        # chatter: how far this frame's edge sits from the average of its two neighbours (steady motion cancels out)
        p, q = f - 1, f + 1
        if p in S and q in S and area[p] and area[q]:
            d = D(f) - (D(p) + D(q)) / 2                                # pixels the edge sits off the straight line
            band = (np.abs(D(f)) < 1.5).astype(np.float32)
            w = cv2.GaussianBlur(band, (0, 0), 12) + 1e-6
            d = d - cv2.GaussianBlur(d * band, (0, 0), 12) / w          # a limb moves its edge smoothly; boiling does not
            chat[f] = float(np.median(np.abs(d[band > 0])))
    if chat:
        base = float(np.median(list(chat.values())))
        hard = {x["frame"] for x in flags if x["check"] in ("lost part", "extra part", "empty", "area")}
        for f, v in chat.items():
            if v > max(t["chatter_min"], t["chatter_ratio"] * base) and not hard & {f - 1, f, f + 1}:
                flag(f, "CHECK", "chatter", v, "edge jitter %.1fx the shot's normal" % (v / max(base, 1e-6)))
    return sorted(flags, key=lambda x: (x["frame"], x["level"] != "FAIL"))


# ---- accepted flags: accepted.json is a list of
#      {pattern, first, last, check, layer, by, why, date, files: {frame: [size, mtime_ns] or null}}

def stamp(path):
    try:
        st = os.stat(path)
        return [st.st_size, st.st_mtime_ns]
    except OSError:
        return None


def load_accepted(path):
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as fh:
            entries = json.load(fh)
        for e in entries:
            e["pattern"], e["first"], e["last"], e["check"], e["layer"], e["by"], e["why"], e["files"]
        return entries
    except (ValueError, KeyError, TypeError) as e:
        raise SetupError("cannot read %s: %r" % (path, e))


def accept(entries, pattern, first, last, check, layer, by, why):
    entries.append(dict(pattern=pattern, first=first, last=last, check=check, layer=layer, by=by, why=why,
                        date=datetime.date.today().isoformat(),
                        files={str(f): stamp(frame_path(pattern, f)) for f in range(first, last + 1)}))


def mark_accepted(flags, entries, pattern):
    """Adds `accepted` to each flag a person has accepted, unless that frame's file has changed since."""
    now = {}
    for x in flags:
        f = x["frame"]
        for e in entries:
            if (e["pattern"], e["check"], e["layer"]) == (pattern, x["check"], x["layer"]) and e["first"] <= f <= e["last"]:
                if f not in now:
                    now[f] = stamp(frame_path(pattern, f))
                if str(f) in e["files"] and e["files"][str(f)] == now[f]:
                    x["accepted"] = dict(by=e["by"], why=e["why"])


def exit_code(flags):
    left = [x for x in flags if not x.get("accepted")]
    return 2 if any(x["level"] == "FAIL" for x in left) else (1 if left else 0)


class Parser(argparse.ArgumentParser):
    def error(self, message):                              # argparse exits with 2, which here means FAIL
        self.print_usage(sys.stderr)
        raise SetupError(message)


def frame_range(text):
    m = re.match(r"^(-?\d+)(?:-(-?\d+))?$", text)
    if not m:
        raise argparse.ArgumentTypeError("write frames as 16-21 or 16")
    return int(m.group(1)), int(m.group(2) or m.group(1))


def run(argv=None):
    ap = Parser(description="Find the frames of a matte sequence that a person should look at.")
    ap.add_argument("pattern", help="path with %%04d or ####")
    ap.add_argument("--first", type=int, required=True); ap.add_argument("--last", type=int, required=True)
    ap.add_argument("--channel", default="A", help="EXR channel, or 'all' for every matte layer (default A)")
    ap.add_argument("--out", default="qc", help="folder for the results")
    ap.add_argument("--no-report", action="store_true", help="skip report.html")
    ap.add_argument("--progress", action="store_true", help="print 'progress N/TOTAL' while reading")
    ap.add_argument("--list-channels", action="store_true", help="print the matte channels as JSON and stop")
    g = ap.add_argument_group("accept flags you have looked at")
    g.add_argument("--accept", type=frame_range, metavar="16-21"); g.add_argument("--check", help='such as "lost part"')
    g.add_argument("--layer", help="default: --channel"); g.add_argument("--by"); g.add_argument("--why")
    o = ap.parse_args(argv)
    if o.last < o.first:
        raise SetupError("--last is before --first")
    pattern = clean_pattern(o.pattern)
    frames = list(range(o.first, o.last + 1))
    there = [f for f in frames if os.path.exists(frame_path(pattern, f))]
    if not there:
        raise SetupError("no frames found for %s, %d to %d" % (pattern, o.first, o.last))

    exr = pattern.lower().endswith(".exr")
    names, broken = set(), None
    if exr:
        for f in there:                                    # one damaged file is a flag, not a set-up mistake
            try:
                names.update(channel_names(frame_path(pattern, f)))
            except Exception as e:
                broken = e
            if names and o.channel != "all" and not o.list_channels:
                break
        if not names:
            raise SetupError("cannot read any of the files: %s" % broken)
    if o.list_channels:
        print(json.dumps(matte_layers(sorted(names)))); return 0
    if exr and o.channel == "all":
        layers = matte_layers(sorted(names))
        if not layers:
            raise SetupError("no matte channels, found: %s" % ", ".join(sorted(names)))
    elif exr:
        try:
            layers = [pick_channel(o.channel, names)]
        except ValueError as e:                            # it may start later in the shot
            for f in there:
                try:
                    names.update(channel_names(frame_path(pattern, f)))
                except Exception:
                    pass
            try:
                layers = [pick_channel(o.channel, names)]
            except ValueError:
                raise SetupError(str(e))
    else:
        layers = ["A"]

    os.makedirs(o.out, exist_ok=True)
    store = os.path.join(o.out, "accepted.json")
    accepted = load_accepted(store)
    if o.accept:
        if not (o.check and o.by and o.why):
            raise SetupError("--accept also needs --check, --by and --why")
        layer = o.layer or (layers[0] if len(layers) == 1 else None)
        if layer not in layers:
            raise SetupError("--accept needs --layer, one of: %s" % ", ".join(layers))
        accept(accepted, pattern, o.accept[0], o.accept[1], o.check, layer, o.by, o.why)
        with open(store, "w", encoding="utf-8") as fh:
            json.dump(accepted, fh, indent=1)

    flags, done = [], 0
    for layer in layers:
        def load(f):
            nonlocal done
            done += 1
            if o.progress:
                print("progress %d/%d" % (done, len(frames) * len(layers)), flush=True)
            return read_alpha(frame_path(pattern, f), layer)
        flags += [dict(x, layer=layer) for x in analyse(frames, load)]
    flags.sort(key=lambda x: (x["frame"], x["level"] != "FAIL"))
    mark_accepted(flags, accepted, pattern)

    qc = dict(pattern=pattern, first=o.first, last=o.last, layers=layers, thresholds=T, flags=flags)
    with open(os.path.join(o.out, "qc.json"), "w", encoding="utf-8") as fh:
        json.dump(qc, fh, indent=1)
    with open(os.path.join(o.out, "qc.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, ["frame", "level", "check", "value", "note", "box", "layer", "accepted"], restval="")
        w.writeheader()
        w.writerows(dict(x, accepted=x["accepted"]["by"] if x.get("accepted") else "") for x in flags)
    if not o.no_report:
        import report
        report.write(qc, os.path.join(o.out, "report.html"))
    for x in flags:
        print("%d  %-5s %-10s %s%s%s" % (x["frame"], x["level"], x["check"], x["note"],
              "  [%s]" % x["layer"] if len(layers) > 1 else "", "  (accepted)" if x.get("accepted") else ""))
    n = sum(1 for x in flags if x.get("accepted"))
    print("%d flags on %d of %d frames%s" % (len(flags), len({x["frame"] for x in flags}), len(frames), ", %d accepted" % n if n else ""))
    return exit_code(flags)


def main(argv=None):
    try:
        return run(argv)
    except SetupError as e:
        print("could not run: %s" % e, file=sys.stderr)
    except Exception as e:                                 # never let a crash look like exit code 1, CHECK
        import traceback
        traceback.print_exc()
        print("could not run: %s" % e, file=sys.stderr)
    return SETUP


if __name__ == "__main__":
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
