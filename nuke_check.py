"""Tests the Nuke button in a real Nuke: draws a small matte with a fault, opens a second Nuke, checks it, closes it.
  .venv\\Scripts\\python.exe nuke_check.py "C:\\Program Files\\Nuke17.1v3\\Nuke17.1.exe" [--nc]
It changes nothing in your Nuke settings or in a Nuke that is already open. Takes about a minute.
"""
import json, os, pathlib, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.abspath(__file__))
DRIVER = r'''
import json, os, sys, time, traceback
import nuke
WORK, ROOT, PYTHON = @WORK@, @ROOT@, @PYTHON@
sys.path.insert(0, ROOT + "/nuke")
out, state = {"steps": []}, {"n": 0, "t": time.time()}

def finish():
    json.dump(out, open(WORK + "/result.tmp", "w")); os.replace(WORK + "/result.tmp", WORK + "/result.json")

def check(name, ok, detail=""):
    out["steps"].append([name, bool(ok), str(detail)])

def step():
    try:
        import matteqc_nuke as m
        p = state.get("panel")
        if time.time() - state["t"] > 90:
            check("finished in time", False, p.status.text() if p else ""); return finish()
        if state["n"] == 0:
            os.environ["MATTEQC_PYTHON"] = PYTHON; m.out_dir = lambda pattern: WORK + "/out"
            out["nuke"], out["nc"] = nuke.NUKE_VERSION_STRING, bool(nuke.env.get("nc"))
            check("menu item", nuke.menu("Nuke").findItem("Matte QC/Check selected Read"))
            open(WORK + "/read.nk", "w").write('Read {\n inputs 0\n file "%s/m.####.exr"\n first 1\n last 30\n frame_mode "start at"\n frame 1001\n origset true\n name MatteQCTest\n}\n' % WORK)
            nuke.nodePaste(WORK + "/read.nk")
            names = [nuke.tcl("value %s.name" % i) for i in nuke.tcl("selected_nodes").split()]
            check("test Read is selected", len(names) == 1, names)
            r = m.selected_read(); check("Read settings", (r["first"], r["last"], r["shift"]) == (1, 30, 1000), r)
            state["panel"] = m.check_selected(); state["n"], state["ticks"], state["t0"] = 1, 0, time.time()
        elif p.proc:
            state["ticks"] += 1
        elif state["n"] == 1:
            check("Nuke stayed responsive", state["ticks"] >= 5, "%d ticks in %.1f s" % (state["ticks"], time.time() - state["t0"]))
            check("channels", [p.channel.itemText(i) for i in range(p.channel.count())] == ["all", "A", "matte.anna", "matte.ben"])
            p.channel.setCurrentText("matte.ben"); p.go.click(); state["n"] = 2
        elif state["n"] == 2:
            rows = [i for i, x in enumerate(p.flags) if x["check"] == "lost part"]
            check("bad frames found", [p.flags[i]["frame"] for i in rows] == [10, 11, 12], p.status.text())
            p.table.setCurrentCell(rows[1], 0); check("click goes to the frame", nuke.frame() == 1011, nuke.frame())
            state["n"] = 3
        elif state["n"] == 3:                      # one tick later, so the picture is up to date
            p.grab().save(WORK + "/panel.png")
            p.accept_flag(p.table.currentRow(), "test"); state["n"] = 4
        elif state["n"] == 4:
            check("accept", len([x for x in p.flags if x.get("accepted")]) == 3)
            p.close(); check("panel closes", not p.isVisible()); return finish()
    except Exception:
        check("no errors", False, traceback.format_exc()); return finish()
    m.QtCore.QTimer.singleShot(50, step)

if nuke.GUI:
    try:
        from PySide6 import QtCore
    except ImportError:
        from PySide2 import QtCore
    QtCore.QTimer.singleShot(4000, step)
'''


def main():
    if len(sys.argv) < 2 or not os.path.isfile(sys.argv[1]):
        sys.exit(__doc__)
    from test_features import two_people
    with tempfile.TemporaryDirectory(prefix="matteqc_", ignore_cleanup_errors=True) as work:
        two_people(pathlib.Path(work)); os.mkdir(os.path.join(work, "start"))
        code = DRIVER
        for k, v in (("@WORK@", work), ("@ROOT@", ROOT), ("@PYTHON@", sys.executable)):
            code = code.replace(k, repr(v.replace("\\", "/")))
        with open(os.path.join(work, "start", "menu.py"), "w", encoding="utf-8") as fh:
            fh.write(code)
        env = dict(os.environ, NUKE_PATH=os.pathsep.join([os.path.join(ROOT, "nuke"), os.path.join(work, "start")]))
        with open(os.path.join(work, "log.txt"), "w") as log:
            p = subprocess.Popen(sys.argv[1:], env=env, stdout=log, stderr=log)
            result, end = os.path.join(work, "result.json"), time.time() + 240
            while not os.path.exists(result) and p.poll() is None and time.time() < end:
                time.sleep(1)
            if p.poll() is None:                          # only the Nuke started above
                p.kill(); p.wait()
        if not os.path.exists(result):
            print("Nuke gave no result. Its last lines:"); print(open(os.path.join(work, "log.txt"), errors="replace").read()[-2000:]); return 1
        with open(result) as fh:
            r = json.load(fh)
        picture = os.path.join(work, "panel.png")
        if os.path.exists(picture):
            os.makedirs(os.path.join(ROOT, "qc"), exist_ok=True); os.replace(picture, os.path.join(ROOT, "qc", "nuke_panel.png"))
    print("Nuke", r.get("nuke"), "Non-commercial" if r.get("nc") else "")
    for name, ok, detail in r["steps"]:
        print("PASS" if ok else "FAIL", name, "" if ok else detail)
    good = bool(r["steps"]) and all(s[1] for s in r["steps"])
    print("all passed" if good else "NOT all passed"); return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
