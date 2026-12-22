"""matteqc: find the frames of a matte sequence that a person should look at.
Usage: python matteqc.py "shots/sh010/matte/alpha.%04d.exr" --first 1001 --last 1100 --out qc [--channel A]
Exit code: 0 = no flags, 1 = CHECK flags only, 2 = at least one FAIL, 3 = could not run.
Needs: numpy, opencv-python-headless, OpenEXR>=3.3. Thresholds are starting values: calibrate on your own shots.
"""
import argparse, csv, json, os, sys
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


def read_alpha(path, channel="A"):
    if path.lower().endswith(".exr"):
        import OpenEXR
        with OpenEXR.File(path, separate_channels=True) as f:
            ch = f.channels()
            if channel not in ch:
                raise ValueError("no channel %r, found: %s" % (channel, ", ".join(sorted(ch))))
            return np.asarray(ch[channel].pixels, np.float32)
    im = cv2.imread(path, cv2.IMREAD_UNCHANGED)
    if im is None:
        raise ValueError("cannot read file")
    scale = float(np.iinfo(im.dtype).max) if im.dtype.kind == "u" else 1.0
    if im.ndim == 3:
        im = im[..., 3] if im.shape[2] == 4 else im[..., 0]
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


def main(argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument("pattern"); ap.add_argument("--first", type=int, required=True)
    ap.add_argument("--last", type=int, required=True); ap.add_argument("--channel", default="A"); ap.add_argument("--out", default="qc")
    o = ap.parse_args(argv)
    if o.last < o.first:
        print("--last is before --first"); return 3
    frames = list(range(o.first, o.last + 1))
    if not any(os.path.exists(o.pattern % f) for f in frames):
        print("no frames found for", o.pattern); return 3
    flags = analyse(frames, lambda f: read_alpha(o.pattern % f, o.channel))
    os.makedirs(o.out, exist_ok=True)
    with open(os.path.join(o.out, "qc.json"), "w") as fh:
        json.dump(dict(pattern=o.pattern, first=o.first, last=o.last, thresholds=T, flags=flags), fh, indent=1)
    with open(os.path.join(o.out, "qc.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, ["frame", "level", "check", "value", "note", "box"]); w.writeheader(); w.writerows(flags)
    for x in flags:
        print("%d  %-5s %-10s %s" % (x["frame"], x["level"], x["check"], x["note"]))
    print("%d flags on %d of %d frames" % (len(flags), len({x["frame"] for x in flags}), len(frames)))
    return 2 if any(x["level"] == "FAIL" for x in flags) else (1 if flags else 0)


if __name__ == "__main__":
    sys.exit(main())
