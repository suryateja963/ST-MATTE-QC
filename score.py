"""Compares the checker with labels made by a person (steps 3 and 4 of matte-qc.md).

  python score.py split                 once: writes split.csv, about a third of the shots held out
  python score.py tune                  score the tuning shots; repeat after each change to T
  python score.py heldout               once, at the very end

labels.csv  shot,model,first,last,fault   one line per bad range; clean shots have the fault `none`.
            Write it BEFORE looking at the checker's output.
shots.csv   shot,model,pattern,first,last,channel   where the mattes are. Has local paths, so git ignores it.
"""
import argparse, csv, json, os, random, sys
from collections import defaultdict
import matteqc

CHECKS = ["unreadable", "size", "nan", "range", "empty", "lost part", "extra part", "area", "hole", "island", "grey core", "chatter"]


def rows(path, columns):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        r = csv.DictReader(fh)
        if not set(columns) <= set(r.fieldnames or []):
            sys.exit("%s needs the columns %s" % (path, ",".join(columns)))
        return [{k: (v or "").strip() for k, v in x.items() if k} for x in r]


def make_split(shots, seed=1):
    """By shot, never by matte: every matte of one shot stays on the same side."""
    names = sorted(set(shots)); random.Random(seed).shuffle(names)
    held = set(names[:max(1, round(len(names) / 3.0))])
    return {n: "heldout" if n in held else "tune" for n in sorted(names)}


def score(labels, results):
    """labels: rows of labels.csv. results: {(shot, model): (frames, flags)}. Returns the counts."""
    per = defaultdict(lambda: dict(found=0, by_other=0, missed=0, false_frames=0)); missed = []
    clean = wrong = 0
    truth = defaultdict(list)
    for l in labels:
        truth[l["shot"], l["model"]].append(l)
    for key, (frames, flags) in results.items():
        bad = set()
        for l in truth[key]:
            if l["fault"] == "none":
                continue
            r = set(range(int(l["first"]), int(l["last"]) + 1)); bad |= r
            hit = {x["check"] for x in flags if x["frame"] in r}
            what = "found" if l["fault"] in hit else ("by_other" if hit else "missed")
            per[l["fault"]][what] += 1
            if what == "missed":
                missed.append(l)
        good = [f for f in frames if f not in bad]
        clean += len(good); wrong += len({x["frame"] for x in flags} & set(good))
        for c, f in {(x["check"], x["frame"]) for x in flags}:
            per[c]["false_frames"] += f not in bad
    return dict(per=dict(per), missed=missed, clean=clean, wrong=wrong)


def show(s):
    print("%-12s %6s %15s %7s %20s" % ("check", "found", "by other check", "missed", "clean frames flagged"))
    for c in sorted(s["per"], key=lambda c: CHECKS.index(c) if c in CHECKS else 99):
        p = s["per"][c]; print("%-12s %6d %15d %7d %20d" % (c, p["found"], p["by_other"], p["missed"], p["false_frames"]))
    for l in s["missed"]:
        print("missed: %(shot)s %(model)s %(first)s-%(last)s %(fault)s" % l)
    long_lost = [l for l in s["missed"] if l["fault"] == "lost part" and int(l["last"]) - int(l["first"]) >= 2]
    rate = 100.0 * s["wrong"] / s["clean"] if s["clean"] else 0
    print("clean frames flagged: %d of %d, %.1f%% (target: 5%% or less)" % (s["wrong"], s["clean"], rate))
    print("lost parts of 3 frames or more missed: %d (target: 0)" % len(long_lost))


def main(argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument("what", choices=["split", "tune", "heldout"])
    ap.add_argument("--labels", default="labels.csv"); ap.add_argument("--shots", default="shots.csv")
    ap.add_argument("--split", default="split.csv"); ap.add_argument("--again", action="store_true", help="run the held-out shots a second time")
    o = ap.parse_args(argv)
    labels = rows(o.labels, ["shot", "model", "first", "last", "fault"])
    if not labels:
        sys.exit("%s has no labels yet" % o.labels)
    odd = {l["fault"] for l in labels} - set(CHECKS) - {"none"}
    if odd:
        sys.exit("unknown faults: %s. Use one of: %s, none" % (", ".join(sorted(odd)), ", ".join(CHECKS)))
    if o.what == "split":
        if os.path.exists(o.split):
            sys.exit("%s exists. Changing the split after tuning would spoil the held-out result." % o.split)
        with open(o.split, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh); w.writerow(["shot", "set"]); w.writerows(make_split(l["shot"] for l in labels).items())
        print("wrote", o.split); return 0
    side = {r["shot"]: r["set"] for r in rows(o.split, ["shot", "set"])}
    new = {l["shot"] for l in labels} - set(side)
    if new:
        sys.exit("not in %s: %s. Add each one by hand." % (o.split, ", ".join(sorted(new))))
    labelled = {(l["shot"], l["model"]) for l in labels}
    todo = [s for s in rows(o.shots, ["shot", "model", "pattern", "first", "last"]) if side.get(s["shot"]) == o.what and (s["shot"], s["model"]) in labelled]
    lost = {k for k in labelled if side[k[0]] == o.what} - {(s["shot"], s["model"]) for s in todo}
    if lost:
        sys.exit("labelled but not in %s: %s" % (o.shots, ", ".join("%s %s" % k for k in sorted(lost))))
    if not todo:
        sys.exit("no %s shots" % o.what)
    done = o.split + ".heldout.json"
    if o.what == "heldout" and os.path.exists(done) and not o.again:
        sys.exit("The held-out shots were already run, see %s. They only count once. --again runs them anyway." % done)
    results = {}
    for s in todo:
        pattern, frames = matteqc.clean_pattern(s["pattern"]), list(range(int(s["first"]), int(s["last"]) + 1))
        if not any(os.path.exists(matteqc.frame_path(pattern, f)) for f in frames):
            sys.exit("no frames found for %s %s: %s" % (s["shot"], s["model"], pattern))
        print("checking", s["shot"], s["model"], flush=True)
        results[s["shot"], s["model"]] = frames, matteqc.analyse(frames, lambda f: matteqc.read_alpha(matteqc.frame_path(pattern, f), s.get("channel") or "A"))
    s = score(labels, results); show(s)
    if o.what == "heldout":
        with open(done, "w", encoding="utf-8") as fh:
            json.dump(dict(s, thresholds=matteqc.T), fh, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
