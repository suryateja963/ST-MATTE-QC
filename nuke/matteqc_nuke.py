"""Matte QC > Check selected Read. Runs matteqc.py in its own Python and lists the flags; click one to go there.

Nuke Non-commercial gives Python 10 nodes per session, shared by every tool. So this file never asks for a
node object: it reads the Read's knobs by name through TCL, which doesn't count.
Runs inside Nuke's Python (3.7 in Nuke 13), so standard library and Qt only.
"""
import getpass
import hashlib
import json
import os
import re
import sys

import nuke

try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:                                     # Nuke 15 and older
    from PySide2 import QtCore, QtGui, QtWidgets

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Variables of Nuke's own Python, Qt and maths libraries. They break another Python if it inherits them.
HOST_VARS = ("PYTHON", "NUKE", "FOUNDRY", "FN_", "QT_", "KMP_", "OMP_", "MKL_", "TCL_", "TK_", "__COMPAT_LAYER")
COLOUR = {"FAIL": "#e5534b", "CHECK": "#e0a526"}


class Problem(Exception):
    """Something the user can fix. Shown as a message."""


def python_exe():
    names = [os.environ.get("MATTEQC_PYTHON", ""), os.path.join(ROOT, ".venv", "Scripts", "python.exe"), os.path.join(ROOT, ".venv", "bin", "python")]
    for p in names:
        if p and os.path.isfile(p):
            return p
    raise Problem("Matte QC's own Python is missing. Expected it here:\n%s\n\nThe README's Install section creates it." % names[1])


def clean_env():
    host = os.path.normcase(os.path.dirname(os.path.abspath(sys.executable)))
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(HOST_VARS)}
    for k in [k for k in env if k.upper() == "PATH"]:
        env[k] = os.pathsep.join(p for p in env[k].split(os.pathsep) if p and not os.path.normcase(os.path.abspath(p)).startswith(host))
    return env


def value(name, knob):
    return nuke.tcl("value %s.%s" % (name, knob))


def typed(name, knob):
    """The knob's text as typed. "value" fills in the frame number: m.####.exr becomes m.0000.exr, frame+499 becomes 0."""
    return nuke.tcl("knob %s.%s" % (name, knob)) or ""      # TCL gives None for an empty knob


def timeline(mode, text, first):
    """How far the timeline frame is from the file's frame number, or None if an expression is too complex."""
    mode, text = (mode or "").replace(" ", "").lower(), (text or "").strip()
    if not text:
        return 0
    if mode == "expression":                            # frame+499 reads file 1499 at frame 1000
        m = re.match(r"^\(?\s*frame\s*(?:([+-])\s*(\d+))?\s*\)?$", text)
        return None if not m else -int((m.group(1) or "+") + (m.group(2) or "0"))
    try:
        n = int(float(text))
    except ValueError:
        return None
    return n - first if mode == "startat" else -n


def selected_read():
    try:
        ids = nuke.tcl("selected_nodes").split()
    except RuntimeError:                                # TCL raises when nothing is selected
        ids = []
    names = [nuke.tcl("value %s.name" % i) for i in ids]
    reads = [n for n in names if nuke.tcl("class %s" % n) == "Read"]
    if len(reads) != 1:
        raise Problem("Select one Read node with a matte sequence, then try again.")
    n = reads[0]
    path = typed(n, "file")
    if "[" in path:                                     # an expression in the path
        path = nuke.tcl("filename %s" % n)
    if not path:
        raise Problem("%s has no file." % n)
    if not re.search(r"#|%0?\d*d", path):
        raise Problem("%s reads a single file. Matte QC needs an image sequence, with %%04d or #### in its name." % n)
    if not os.path.isabs(path):
        raise Problem("%s uses a relative path. Give it the full path, then try again:\n%s" % (n, path))
    first, last = int(float(value(n, "first"))), int(float(value(n, "last")))
    return dict(name=n, pattern=path.replace("\\", "/"), first=first, last=last, shift=timeline(value(n, "frame_mode"), typed(n, "frame"), first))


def out_dir(pattern):
    """One folder per sequence in the user's home, never next to the mattes. Accepted flags live there too."""
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", os.path.basename(pattern).split(".")[0]) or "matte"
    return os.path.join(os.path.expanduser("~"), "MatteQC", "%s_%s" % (name, hashlib.md5(pattern.lower().encode("utf-8")).hexdigest()[:8]))


def run_around(flags, i):
    """First and last frame of the unbroken run that flag i belongs to."""
    same = {x["frame"] for x in flags if all(x.get(k) == flags[i].get(k) for k in ("check", "layer", "accepted"))}
    a = b = flags[i]["frame"]
    while a - 1 in same:
        a -= 1
    while b + 1 in same:
        b += 1
    return a, b


class Panel(QtWidgets.QDialog):
    def __init__(self, read, parent=None):
        super(Panel, self).__init__(parent)
        self.read, self.flags, self.proc, self.buffer, self.errors, self.then = read, [], None, "", "", None
        self.python, self.out = python_exe(), out_dir(read["pattern"])
        self.setWindowTitle("Matte QC: %s" % read["name"]); self.resize(720, 460)
        self.path = QtWidgets.QLabel(os.path.basename(read["pattern"])); self.path.setToolTip(read["pattern"])
        self.first, self.last = QtWidgets.QSpinBox(), QtWidgets.QSpinBox()
        for box, v in ((self.first, read["first"]), (self.last, read["last"])):
            box.setRange(-1000000, 10000000); box.setValue(v)
        self.channel = QtWidgets.QComboBox(); self.channel.setMinimumWidth(150)
        self.go = QtWidgets.QPushButton("Check"); self.go.clicked.connect(self.start_or_stop)
        self.status, self.bar = QtWidgets.QLabel(""), QtWidgets.QProgressBar(); self.bar.setTextVisible(False); self.bar.setMaximumHeight(6)
        self.status.setWordWrap(True)
        self.table = QtWidgets.QTableWidget(0, 5); self.table.setHorizontalHeaderLabels(["Frame", "Level", "Check", "Layer", "What was found"])
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers); self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection); self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.cellClicked.connect(lambda r, c: self.jump(r)); self.table.currentCellChanged.connect(lambda r, *a: self.jump(r))
        self.ok = QtWidgets.QPushButton("Accept"); self.ok.setEnabled(False); self.ok.clicked.connect(self.accept_run)
        self.report = QtWidgets.QPushButton("Open report"); self.report.setEnabled(False); self.report.clicked.connect(self.open_report)
        top, low, box = QtWidgets.QHBoxLayout(), QtWidgets.QHBoxLayout(), QtWidgets.QVBoxLayout(self)
        for w in (self.path, None, QtWidgets.QLabel("Frames"), self.first, QtWidgets.QLabel("to"), self.last, QtWidgets.QLabel("Channel"), self.channel, self.go):
            top.addStretch(1) if w is None else top.addWidget(w)
        low.addWidget(self.ok); low.addStretch(1); low.addWidget(self.report)
        box.addLayout(top); box.addWidget(self.bar); box.addWidget(self.status); box.addWidget(self.table, 1); box.addLayout(low)
        self.launch(["--list-channels"], self.channels_ready); self.status.setText("Reading the channel names...")

    # ---- the checker, in its own process. QProcess signals arrive on Nuke's main thread and nothing here waits.
    def launch(self, extra, done):
        self.buffer, self.errors, self.then = "", "", done
        env = QtCore.QProcessEnvironment()
        for k, v in clean_env().items():
            env.insert(k, v)
        env.insert("PYTHONIOENCODING", "utf-8")
        self.proc = p = QtCore.QProcess(self); p.setProcessEnvironment(env)
        p.readyReadStandardOutput.connect(self.read_output); p.readyReadStandardError.connect(self.read_errors)
        p.finished.connect(lambda code, *a: self.ended(p, code)); p.errorOccurred.connect(lambda e: self.failed(p))
        self.go.setText("Stop"); self.bar.setRange(0, 0)
        p.start(self.python, ["-u", os.path.join(ROOT, "matteqc.py"), self.read["pattern"], "--first", str(self.first.value()), "--last", str(self.last.value()), "--out", self.out] + extra)

    def read_output(self):
        self.buffer += bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        m = re.findall(r"progress (\d+)/(\d+)", self.buffer)
        if m:
            i, n = map(int, m[-1]); self.bar.setRange(0, n); self.bar.setValue(i)
            self.status.setText("Reading %d of %d" % (i, n) if i < n else "Comparing the frames...")

    def read_errors(self):
        self.errors += bytes(self.proc.readAllStandardError()).decode("utf-8", "replace")

    def failed(self, p):
        if p is self.proc and p.state() == QtCore.QProcess.NotRunning and p.error() == QtCore.QProcess.FailedToStart:
            self.idle(); self.status.setText("Could not start %s" % self.python)

    def ended(self, p, code):
        if p is not self.proc:                          # stopped by the user
            return
        self.read_output(); self.read_errors(); self.idle()
        if code not in (0, 1, 2):
            lines = [l for l in self.errors.splitlines() if l.strip()]
            self.status.setText(lines[-1] if lines else "The checker stopped with code %d" % code); return
        self.then()

    def idle(self):
        self.proc = None; self.go.setText("Check"); self.bar.setRange(0, 1); self.bar.setValue(0)

    def stop(self):
        p, self.proc = self.proc, None
        if p:
            p.kill(); p.waitForFinished(2000)
        self.idle()

    def closeEvent(self, e):
        self.stop(); super(Panel, self).closeEvent(e)

    # ---- steps
    def channels_ready(self):
        names = json.loads(self.buffer.strip().splitlines()[-1])
        self.channel.clear()
        self.channel.addItems((["all"] if len(names) > 1 else []) + names)
        if "A" in names:
            self.channel.setCurrentText("A")
        self.channel.setEnabled(bool(names))
        if not names and self.read["pattern"].lower().endswith(".exr"):
            self.channel.setEditable(True); self.channel.setEnabled(True)
            self.status.setText("This EXR has no channel named like a matte. Type the channel name, then press Check."); return
        self.check()

    def start_or_stop(self):
        if self.proc:
            self.stop(); self.status.setText("Stopped.")
        else:
            self.check()

    def check(self, extra=()):
        self.status.setText("Starting..."); self.ok.setEnabled(False)
        self.launch(["--progress", "--channel", self.channel.currentText() or "A"] + list(extra), self.results_ready)

    def results_ready(self):
        with open(os.path.join(self.out, "qc.json"), encoding="utf-8") as fh:
            self.flags = json.load(fh)["flags"]
        t = self.table; t.blockSignals(True); t.setRowCount(0); t.setRowCount(len(self.flags))
        for r, x in enumerate(self.flags):
            for c, text in enumerate([str(x["frame"]), "accepted" if x.get("accepted") else x["level"], x["check"], x["layer"], x["note"]]):
                item = QtWidgets.QTableWidgetItem(text)
                if x.get("accepted"):
                    item.setForeground(QtGui.QColor("#808080")); item.setToolTip("%s: %s" % (x["accepted"]["by"], x["accepted"]["why"]))
                elif c == 1:
                    item.setForeground(QtGui.QColor(COLOUR[x["level"]]))
                t.setItem(r, c, item)
        t.setCurrentCell(-1, -1); t.resizeColumnsToContents(); t.horizontalHeader().setStretchLastSection(True); t.blockSignals(False)
        left = {x["frame"] for x in self.flags if not x.get("accepted")}
        text = "%d frames to look at. Click a row to go to that frame." % len(left) if left else "Nothing to look at."
        if self.read["shift"] is None:
            text += " This Read has a frame expression, so rows go to the file's own frame number."
        self.status.setText(text); self.report.setEnabled(True)

    def jump(self, row):
        if 0 <= row < len(self.flags):
            nuke.frame(self.flags[row]["frame"] + (self.read["shift"] or 0))
            a, b = run_around(self.flags, row); x = self.flags[row]
            self.ok.setText("Accept %s, %s" % (a if a == b else "%d-%d" % (a, b), x["check"])); self.ok.setEnabled(not x.get("accepted") and self.proc is None)

    def accept_run(self):
        row = self.table.currentRow()
        if row < 0:
            return
        why, yes = QtWidgets.QInputDialog.getText(self, "Accept these frames", "Why is this fine?")
        if yes and why.strip():
            self.accept_flag(row, why.strip())

    def accept_flag(self, row, why):
        a, b = run_around(self.flags, row); x = self.flags[row]
        self.check(["--accept", "%d-%d" % (a, b), "--check", x["check"], "--layer", x["layer"], "--by", getpass.getuser(), "--why=" + why])

    def open_report(self):
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(os.path.join(self.out, "report.html")))


_panel = None


def main_window():
    for w in QtWidgets.QApplication.topLevelWidgets():
        if w.inherits("QMainWindow") and w.metaObject().className() == "Foundry::UI::DockMainWindow":
            return w
    return None


def check_selected():
    global _panel
    try:
        panel = Panel(selected_read(), main_window())
    except Problem as e:
        nuke.message(str(e)); return None
    if _panel is not None:
        try:
            _panel.close()
        except RuntimeError:                            # Qt already deleted it
            pass
    _panel = panel; panel.show()
    return panel
