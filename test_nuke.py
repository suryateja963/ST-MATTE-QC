"""The Nuke side, with a stand-in for Nuke. nuke_check.py does the same in the real one."""
import importlib.util, os, re, sys, time, types
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
QT = importlib.util.find_spec("PySide6") is not None


class FakeNuke(types.ModuleType):
    def __init__(self):
        types.ModuleType.__init__(self, "nuke"); self.nodes, self.selected, self.frames, self.messages = {}, [], [], []

    def tcl(self, text):
        cmd, _, arg = text.partition(" ")
        if cmd == "selected_nodes":
            if not self.selected:
                raise RuntimeError("No nodes selected")
            return " ".join("id_" + n for n in self.selected)
        name, _, knob = arg.partition("."); name = name.replace("id_", "")
        if cmd == "class":
            return self.nodes[name]["class"]
        if cmd == "knob":                                  # the text as typed, None when empty
            return str(self.nodes[name].get(knob, "")) or None
        if cmd == "value":                                 # like Nuke 17.1: fills in the frame number
            v = name if knob == "name" else str(self.nodes[name].get(knob, ""))
            return "0" if knob == "frame" else re.sub(r"#+|%0?\d*d", "0000", v) or None
        raise AssertionError(text)

    def frame(self, n):
        self.frames.append(n)

    def message(self, text):
        self.messages.append(text)


@pytest.fixture
def env(monkeypatch):
    nuke = FakeNuke(); monkeypatch.setitem(sys.modules, "nuke", nuke)
    if not QT:                                             # the plain functions need no Qt
        blank = types.ModuleType("PySide6")
        blank.QtCore = blank.QtGui = types.SimpleNamespace(); blank.QtWidgets = types.SimpleNamespace(QDialog=object)
        monkeypatch.setitem(sys.modules, "PySide6", blank)
    spec = importlib.util.spec_from_file_location("matteqc_nuke", os.path.join(HERE, "nuke", "matteqc_nuke.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return nuke, m


def read(nuke, **k):
    nuke.nodes["Read1"] = dict({"class": "Read", "file": "/shots/m.####.exr", "first": "1001", "last": "1100", "frame_mode": "expression"}, **k); nuke.selected = ["Read1"]


def test_selected_read(env):
    nuke, m = env
    with pytest.raises(m.Problem):
        m.selected_read()
    if os.name == "nt":
        read(nuke, file="D:/shots/m.####.exr")
    else:
        read(nuke)
    r = m.selected_read(); assert (r["first"], r["last"], r["shift"]) == (1001, 1100, 0)
    read(nuke, file=r["pattern"], frame_mode="start at", frame="1"); assert m.selected_read()["shift"] == -1000
    for bad in ("/shots/m.exr", "m.%04d.exr", ""):
        read(nuke, file=bad)
        with pytest.raises(m.Problem):
            m.selected_read()


def test_file_frame_to_timeline(env):
    t = env[1].timeline
    assert t("expression", "", 1001) == 0 and t("expression", "frame+499", 1001) == -499
    assert t("start at", "1", 1001) == -1000                  # file 1001 shows at frame 1
    assert t("offset", "10", 500) == -10                      # file 510 shows at frame 500
    assert t("expression", "frame*2", 1) is None


def test_run_and_env(env, monkeypatch):
    m = env[1]
    flags = [dict(frame=f, check="hole", layer="A") for f in (3, 4, 5, 8)] + [dict(frame=6, check="area", layer="A")]
    assert m.run_around(flags, 1) == (3, 5) and m.run_around(flags, 3) == (8, 8)
    monkeypatch.setenv("PYTHONHOME", "x"); assert "PYTHONHOME" not in m.clean_env()


@pytest.mark.skipif(not QT, reason="PySide6 is only in Nuke; install it to run the panel here")
def test_panel_checks_jumps_and_accepts(env, monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen"); monkeypatch.setenv("MATTEQC_PYTHON", sys.executable)
    from PySide6 import QtWidgets
    from test_features import two_people
    nuke, m = env
    base = set(dir(QtWidgets.QDialog)) - {"closeEvent"}      # hiding one of Qt's own names, such as done, crashes Nuke on close
    assert not {k for k in vars(m.Panel) if not k.startswith("__") and k != "staticMetaObject"} & base
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    monkeypatch.setattr(m, "out_dir", lambda p: str(tmp_path / "out")); two_people(tmp_path)

    def wait(p):
        end = time.time() + 60
        while p.proc and time.time() < end:
            app.processEvents(); time.sleep(.01)
        assert p.proc is None, p.status.text()
    assert m.check_selected() is None and nuke.messages
    read(nuke, file=str(tmp_path / "m.####.exr"), first="1", last="30", frame_mode="start at", frame="1001")
    p = m.check_selected(); wait(p)
    assert [p.channel.itemText(i) for i in range(p.channel.count())] == ["all", "A", "matte.anna", "matte.ben"]
    p.channel.setCurrentText("matte.ben"); p.go.click(); wait(p)
    row = [i for i, x in enumerate(p.flags) if x["check"] == "lost part"][0]
    assert not nuke.frames
    p.table.setCurrentCell(row, 0); assert nuke.frames[-1] == 1010 and p.ok.text() == "Accept 10-12, lost part"
    p.accept_flag(row, "- fine"); wait(p)
    assert {x["frame"] for x in p.flags if x.get("accepted")} == {10, 11, 12}
    p.last.setValue(-5); p.go.click(); wait(p); assert "could not run" in p.status.text()
    p.go.click(); p.go.click(); assert p.proc is None and p.status.text() == "Stopped."
    assert not {k for k, v in vars(p).items() if type(v).__name__ not in ("SignalInstance", "type")} & base
    p.close(); assert not p.isVisible()
    p = m.check_selected(); p.close(); app.processEvents(); assert p.proc is None      # closed while it is still running
