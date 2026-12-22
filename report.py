"""Turns qc.json into one HTML file: a strip with a tick per frame, then a row per run of bad frames.
Usage: python report.py qc/qc.json     (matteqc.py also writes it after every check)
The pictures are inside the file and it has no outside links, so it can be mailed as it is.
"""
import base64, json, os, sys
from html import escape
import numpy as np
import cv2
import matteqc

WIDTH = 360                # width of each picture
MOST = 200                 # rows with pictures; a report with more is not read anyway

CSS = """
:root{--bg:#17191c;--panel:#202327;--line:#343940;--text:#e8eaed;--dim:#9aa1ab;--ok:#3c7a57;--check:#e0a526;--fail:#e5534b}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 "Segoe UI",system-ui,sans-serif}
main{max-width:1240px;margin:0 auto;padding:28px 24px 60px}h1{font-size:26px;margin:0;font-weight:600}
.pass h1{color:#63c08b}.check h1{color:var(--check)}.fail h1{color:var(--fail)}
.path{color:var(--dim);overflow-wrap:anywhere;margin:4px 0 0}h2{font-size:15px;font-weight:600;margin:26px 0 6px}
.strip{display:flex;height:34px;background:var(--panel);border-radius:3px;overflow:hidden}
.strip a,.strip i{flex:1 1 0;min-width:0;background:var(--ok);border-right:1px solid var(--bg)}
.strip.dense a,.strip.dense i{border-right:0}.strip .CHECK{background:var(--check)}.strip .FAIL{background:var(--fail)}.strip .done{background:#6b727c}
.ends{display:flex;justify-content:space-between;color:var(--dim);font-size:13px;margin-top:3px}
.key{color:var(--dim);font-size:13px;margin:10px 0 0}.key b{display:inline-block;width:11px;height:11px;margin:0 5px 0 14px;border-radius:2px;vertical-align:-1px}.key b:first-child{margin-left:0}
section:first-of-type{margin-top:22px}section{border-top:1px solid var(--line);padding:18px 0}section h3{font-size:18px;margin:0;font-weight:600}
section h3 span{font-size:13px;padding:1px 7px;border-radius:3px;margin-right:8px;color:#111;vertical-align:2px}
.FAIL h3 span{background:var(--fail)}.CHECK h3 span{background:var(--check)}section p{margin:3px 0 12px;color:var(--dim)}
.pics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}figure{margin:0}figure img,.none{width:100%;display:block;background:#000;border-radius:3px}
.none{aspect-ratio:16/9;display:grid;place-items:center;color:var(--dim);background:var(--panel);font-size:13px;text-align:center;padding:8px}
figcaption{font-size:13px;color:var(--dim);margin-top:4px}.accepted{opacity:.45}.accepted h3 span{background:#6b727c}
"""


def runs(flags):
    """Joins flags on neighbouring frames that say the same thing: 16, 17 ... 21 lost part -> one run."""
    out, last = [], {}
    for x in sorted(flags, key=lambda x: x["frame"]):
        key = (x["layer"], x["check"], x["level"], json.dumps(x.get("accepted"), sort_keys=True))
        r = last.get(key)
        if r and x["frame"] <= r[-1]["frame"] + 1:
            r.append(x)
        else:
            last[key] = [x]; out.append(last[key])
    return sorted(out, key=lambda r: (bool(r[0].get("accepted")), r[0]["frame"], r[0]["level"] != "FAIL"))


def span(a, b):
    return str(a) if a == b else "%d-%d" % (a, b)


def picture(qc, layer, frame, box=None):
    if not qc["first"] <= frame <= qc["last"]:
        return '<div class="none">outside the checked range</div>'
    try:
        a = np.nan_to_num(matteqc.read_alpha(matteqc.frame_path(qc["pattern"], frame), layer), posinf=1, neginf=0)
    except Exception:
        return '<div class="none">cannot be read</div>'
    s = WIDTH / float(a.shape[1])
    im = cv2.resize((np.clip(a, 0, 1) * 255).astype(np.uint8), (WIDTH, max(1, round(a.shape[0] * s))), interpolation=cv2.INTER_AREA)
    im = cv2.cvtColor(im, cv2.COLOR_GRAY2BGR)
    if box:
        x, y, w, h = [v * s for v in box]
        cv2.rectangle(im, (int(x) - 3, int(y) - 3), (int(x + w) + 3, int(y + h) + 3), (60, 60, 255), 2)
    jpg = cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 82])[1]
    return '<img alt="matte, frame %d" src="data:image/jpeg;base64,%s">' % (frame, base64.b64encode(jpg.tobytes()).decode())


def strip(qc, layer, rows):
    state, link = {}, {}
    rank = {"done": 1, "CHECK": 2, "FAIL": 3}
    for i, r in enumerate(rows):
        for x in r:
            if x["layer"] == layer:
                s = "done" if x.get("accepted") else x["level"]
                if rank[s] > rank.get(state.get(x["frame"]), 0):
                    state[x["frame"]], link[x["frame"]] = s, i
    ticks = []
    for f in range(qc["first"], qc["last"] + 1):
        if f in state:
            ticks.append('<a class="%s" href="#r%d" title="%d"></a>' % (state[f], link[f], f))
        else:
            ticks.append('<i title="%d"></i>' % f)
    dense = " dense" if len(ticks) > 250 else ""
    return '<div class="strip%s">%s</div><div class="ends"><span>%d</span><span>%d</span></div>' % (dense, "".join(ticks), qc["first"], qc["last"])


def html(qc):
    rows, many = runs(qc["flags"]), len(qc["layers"]) > 1
    code = matteqc.exit_code(qc["flags"])
    word = ("pass", "check", "fail")[code]
    left = {x["frame"] for x in qc["flags"] if not x.get("accepted")}
    total = qc["last"] - qc["first"] + 1
    title = {"pass": "Pass", "check": "Check: look at %d of %d frames", "fail": "Fail: look at %d of %d frames"}[word]
    title = title % (len(left), total) if left else title
    p = ['<!DOCTYPE html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Matte QC: %s</title><style>%s</style><main class="%s">' % (word, CSS, word),
         '<h1>%s</h1><p class="path">%s, frames %d-%d</p>' % (title, escape(qc["pattern"]), qc["first"], qc["last"])]
    for layer in qc["layers"]:
        p.append(("<h2>%s</h2>" % escape(layer) if many else "<h2>Frames</h2>") + strip(qc, layer, rows))
    p.append('<p class="key"><b style="background:var(--fail)"></b>Fail: do not deliver as it is<b style="background:var(--check)"></b>Check: look at it'
             '<b style="background:#6b727c"></b>Accepted by a person<b style="background:var(--ok)"></b>Nothing found</p>')
    if not rows:
        p.append("<h2>No flags. This tool does not judge hair, or whether the right person was selected.</h2>")
    for i, r in enumerate(rows):
        a, b = r[0]["frame"], r[-1]["frame"]
        worst = max(r, key=lambda x: abs(x["value"]))
        ok = r[0].get("accepted")
        p.append('<section id="r%d" class="%s%s"><h3><span>%s</span>%s, %s%s</h3><p>%s%s</p>' % (
            i, r[0]["level"], " accepted" if ok else "", "ACCEPTED" if ok else r[0]["level"], span(a, b), escape(r[0]["check"]),
            " (%s)" % escape(r[0]["layer"]) if many else "", escape(worst["note"]),
            ". Accepted by %s: %s" % (escape(ok["by"]), escape(ok["why"])) if ok else ""))
        if i < MOST:
            layer = r[0]["layer"]
            p.append('<div class="pics">')
            for f, name, box in ((a - 1, "before", None), (worst["frame"], "flagged", worst["box"]), (b + 1, "after", None)):
                p.append("<figure>%s<figcaption>%d, %s</figcaption></figure>" % (picture(qc, layer, f, box), f, name))
            p.append("</div>")
        p.append("</section>")
    p.append("</main></html>")
    return "".join(p)


def write(qc, path):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(html(qc))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python report.py qc/qc.json")
    with open(sys.argv[1], encoding="utf-8") as fh:
        write(json.load(fh), os.path.join(os.path.dirname(os.path.abspath(sys.argv[1])), "report.html"))
