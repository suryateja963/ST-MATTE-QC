"""Set-up mistakes, cropped EXRs, layers, accepted flags, the report and the scoring. Small drawn shapes only."""
import json, os, re
import numpy as np, cv2, OpenEXR, pytest
import matteqc as q, report, score

H, W = 270, 480
SPAN = ["--first", "1", "--last", "30"]


def disc(f, x=150, cut=False):
    a = np.zeros((H, W), np.float32)
    cv2.circle(a, (x + f, 130), 60, 1, -1, cv2.LINE_AA)
    if cut:
        a[130:] = 0
    return a


def write(path, channels, crop=False):
    head = {"type": OpenEXR.scanlineimage, "compression": OpenEXR.ZIP_COMPRESSION}
    if crop:
        ys, xs = np.where(np.max(list(channels.values()), axis=0) > 0)
        x0, y0, x1, y1 = [int(v) for v in (xs.min(), ys.min(), xs.max(), ys.max())]
        channels = {k: v[y0:y1 + 1, x0:x1 + 1] for k, v in channels.items()}
        head.update(dataWindow=(np.array([x0, y0], np.int32), np.array([x1, y1], np.int32)),
                    displayWindow=(np.array([0, 0], np.int32), np.array([W - 1, H - 1], np.int32)))
    OpenEXR.File(head, {k: np.ascontiguousarray(v) for k, v in channels.items()}).write(str(path))


def go(d, *extra, name="m.%04d.exr"):
    code = q.main([str(d / name)] + SPAN + ["--out", str(d / "qc")] + list(extra))
    f = d / "qc" / "qc.json"
    return code, (json.loads(f.read_text())["flags"] if f.exists() else None)


def two_people(d, bad=(10, 11, 12)):
    for f in range(1, 31):
        anna, ben = disc(f, 90), disc(f, 330, cut=f in bad)
        write(d / ("m.%04d.exr" % f), {"R": anna, "A": np.maximum(anna, ben), "matte.anna": anna, "matte.ben": ben})


# ---- the three problems found on 2026-12-22

def test_cropped_exr_is_put_back_in_the_full_frame(tmp_path):
    for f in range(1, 31):
        write(tmp_path / ("m.%04d.exr" % f), {"A": disc(f, cut=f == 9)}, crop=True)
    assert np.array_equal(q.read_alpha(str(tmp_path / "m.0005.exr")), disc(5))
    code, flags = go(tmp_path)
    assert code == 2 and {x["frame"] for x in flags} == {9}
    x, y, w, h = [x for x in flags if x["check"] == "lost part"][0]["box"]
    assert abs(x + w / 2. - 159) < 12 and y > 115                      # the box is in full-frame pixels


def test_data_outside_the_picture_is_dropped():
    full = q.to_display(np.ones((20, 20), np.float32), [[-5, -5], [14, 14]], [[0, 0], [9, 29]])
    assert full.shape == (30, 10) and full[:15].all() and not full[15:].any()
    assert not q.to_display(np.ones((2, 2), np.float32), [[50, 50], [51, 51]], [[0, 0], [9, 9]]).any()


def test_a_shot_that_is_empty_on_every_frame_fails():
    flags = q.analyse(list(range(5)), lambda f: np.zeros((H, W), np.float32))
    assert [(x["frame"], x["level"], x["check"]) for x in flags] == [(f, "FAIL", "empty") for f in range(5)]


def test_hashes_work_and_mistakes_exit_3(tmp_path, capsys):
    for f in range(1, 31):
        write(tmp_path / ("m.%04d.exr" % f), {"A": disc(f)})
    assert go(tmp_path, name="m.####.exr") == (0, [])
    os.remove(str(tmp_path / "qc" / "qc.json"))
    for extra, name in ((["--channel", "nope"], "m.%04d.exr"), ([], "m.exr"), ([], "x.%04d.exr"), (["--bad-option"], "m.%04d.exr"), (["--accept", "x"], "m.%04d.exr")):
        assert go(tmp_path, *extra, name=name) == (3, None)
        assert "could not run" in capsys.readouterr().err
    go(tmp_path, "--channel", "nope")
    assert "found: A" in capsys.readouterr().err


# ---- reading

def test_paths_and_channel_names():
    assert q.frame_path(q.clean_pattern("D:/100%_done/m.####.exr"), 7) == "D:/100%_done/m.0007.exr"
    assert q.frame_path("a_%05d_.png", 12) == "a_00012_.png"
    assert q.pick_channel("anna.alpha", ["A", "anna.A"]) == "anna.A" and q.pick_channel("rgba.alpha", ["A", "R"]) == "A"
    assert q.matte_layers(["A", "R", "Z", "anna.A", "matte.ben", "depth.Z"]) == ["A", "anna.A", "matte.ben"]


def test_png_with_a_solid_alpha_uses_the_colour(tmp_path):
    grey = (disc(1) * 255).astype(np.uint8)
    p = str(tmp_path / "\u00e9.png")                                     # a name cv2.imread cannot open on Windows
    for alpha, want in ((np.full_like(grey, 255), grey), (grey, grey)):
        cv2.imencode(".png", np.dstack([grey, grey, grey, alpha]))[1].tofile(p)
        assert np.array_equal((q.read_alpha(p) * 255).round().astype(np.uint8), want)


# ---- several people, accepted flags

def test_two_people_and_an_acceptance_that_ends_on_a_new_render(tmp_path):
    two_people(tmp_path)
    code, flags = go(tmp_path, "--channel", "all")
    assert code == 2 and {x["frame"] for x in flags if x["layer"] == "matte.ben" and x["check"] == "lost part"} == {10, 11, 12}
    assert not [x for x in flags if x["layer"] == "matte.anna"]
    ben = ["--channel", "matte.ben"]
    for check in sorted({x["check"] for x in flags if x["layer"] == "matte.ben"}):
        code, flags = go(tmp_path, *(ben + ["--accept", "10-12", "--check", check, "--by", "ST", "--why", "a table hides him"]))
    assert code == 0 and flags and all(x["accepted"]["by"] == "ST" for x in flags)
    page = (tmp_path / "qc" / "report.html").read_text(encoding="utf-8")
    assert "a table hides him" in page and "Pass" in page
    p = str(tmp_path / "m.0011.exr"); s = os.stat(p); os.utime(p, ns=(s.st_atime_ns, s.st_mtime_ns + 2 * 10 ** 9))
    code, flags = go(tmp_path, *ben)
    assert code == 2 and {x["frame"] for x in flags if not x.get("accepted")} == {11}


def test_a_broken_accepted_file_stops_the_run(tmp_path):
    two_people(tmp_path); (tmp_path / "qc").mkdir(); (tmp_path / "qc" / "accepted.json").write_text("{")
    assert go(tmp_path)[0] == 3


def test_list_channels(tmp_path, capsys):
    two_people(tmp_path)
    assert q.main([str(tmp_path / "m.%04d.exr")] + SPAN + ["--list-channels"]) == 0
    assert json.loads(capsys.readouterr().out) == ["A", "matte.anna", "matte.ben"]


# ---- report

def test_report_groups_frames_and_has_no_links(tmp_path):
    two_people(tmp_path, bad=(10, 11, 12, 20)); go(tmp_path, "--channel", "matte.ben")
    page = (tmp_path / "qc" / "report.html").read_text(encoding="utf-8")
    assert "10-12, lost part" in page and "20, lost part" in page
    assert "http" not in page and page.count("data:image/jpeg") >= 6
    assert len(re.findall(r'<[ai] [^>]*title="\d+"', page)) == 30


def test_report_escapes_names():
    page = report.html(dict(pattern="<b>.%04d.exr", first=1, last=2, layers=["A"], flags=[dict(frame=1, level="FAIL", check="unreadable", value=0, note="<script>", box=None, layer="A")]))
    assert "<script>" not in page and "<b>.%04d" not in page


# ---- scoring

def test_score_counts_and_split():
    labels = [dict(shot="a", model="m", first="3", last="5", fault="lost part"), dict(shot="a", model="m", first="8", last="8", fault="hole"), dict(shot="b", model="m", first="", last="", fault="none")]
    hit = lambda f, c: dict(frame=f, check=c)
    s = score.score(labels, {("a", "m"): (list(range(10)), [hit(4, "lost part"), hit(4, "area"), hit(9, "island")]), ("b", "m"): (list(range(10)), [])})
    assert s["per"]["lost part"]["found"] == 1 and s["per"]["hole"]["missed"] == 1
    assert s["per"]["area"]["false_frames"] == 0 and s["per"]["island"]["false_frames"] == 1 and (s["wrong"], s["clean"]) == (1, 16)
    split = score.make_split(["s%d" % i for i in range(10)] * 2)
    assert sorted(split.values()).count("heldout") == 3 and split == score.make_split(split)


def test_heldout_runs_once(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path); two_people(tmp_path)
    open("labels.csv", "w").write("shot,model,first,last,fault\ns1,m,10,12,lost part\n")
    open("split.csv", "w").write("shot,set\ns1,heldout\n")
    open("shots.csv", "w").write("shot,model,pattern,first,last,channel\ns1,m,%s,1,30,matte.ben\n" % (tmp_path / "m.####.exr"))
    assert score.main(["heldout"]) == 0 and "lost parts of 3 frames or more missed: 0" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        score.main(["heldout"])
