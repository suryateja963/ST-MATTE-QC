"""Made-up walking figure with known faults. Proves the code works; it does NOT prove the thresholds suit real shots."""
import sys, numpy as np, cv2, pytest
import matteqc as q
N = 80

def figure(t, seed, n=N, h=540, w=960):
    r = np.random.RandomState(seed); sp, sw, ph, sz = r.uniform(-3, 3), r.uniform(8, 28), r.uniform(0, 6), r.uniform(.8, 1.15)
    im = np.zeros((h, w), np.uint8); cx, cy = 480 + sp * (t - n / 2), 250 + 4 * np.sin(t / 3. + ph); P = lambda x, y: (int(round((cx + x * sz) * 16)), int(round((cy + y * sz) * 16)))
    def limb(x, y, ang, L, th):
        a = np.deg2rad(ang); cv2.line(im, P(x, y), P(x + L * np.sin(a), y + L * np.cos(a)), 255, int(th * sz), cv2.LINE_AA, 4)
    s = sw * np.sin(t / 4. + ph)
    cv2.ellipse(im, P(0, 0), (int(45 * sz * 16), int(85 * sz * 16)), 0, 0, 360, 255, -1, cv2.LINE_AA, 4); cv2.circle(im, P(0, -115), int(32 * sz * 16), 255, -1, cv2.LINE_AA, 4)
    limb(-22, 65, s, 130, 34); limb(22, 65, -s, 130, 34); limb(-40, -50, -s, 110, 22); limb(40, -50, s, 110, 22)
    return cv2.GaussianBlur(im, (0, 0), 1.2).astype(np.float32) / 255, (cx, cy, sz)

def shot(seed, bad):
    r = np.random.RandomState(100 + seed); F = {}
    for t in range(N):
        a, (cx, cy, sz) = figure(t, seed)
        if bad:
            if t == 0 or 16 <= t <= 21: a[int(cy + 70 * sz):] = 0                       # legs gone, like SHOT-118
            if t == 30: cv2.circle(a, (int(cx), int(cy)), 9, 0, -1)
            if t == 38: cv2.circle(a, (120, 80), 9, 1, -1)
            if 46 <= t <= 53:                                                          # boiling edge
                nx, ny = [cv2.GaussianBlur(r.randn(*a.shape).astype(np.float32), (0, 0), 6) * 6 * 9 for _ in 'xy']
                y, x = np.mgrid[:a.shape[0], :a.shape[1]].astype(np.float32); a = cv2.remap(a, x + nx, y + ny, 1)
            if t == 60: a[:] = 0
            if t == 68: a *= .8
            if t == 74: a[5, 5] = np.nan
        F[t] = a
    return F
TRUTH = {**{t: "lost part" for t in [0, *range(16, 22)]}, 30: "hole", 38: "island", **{t: "chatter" for t in range(46, 54)}, 60: "empty", 68: "grey core", 74: "nan"}

@pytest.mark.parametrize("seed", range(10))
def test_finds_every_fault(seed):
    F = shot(seed, True); got = {(x["frame"], x["check"]) for x in q.analyse(list(F), F.__getitem__)}
    missed = [(f, c) for f, c in TRUTH.items() if (f, c) not in got]
    assert not missed

@pytest.mark.parametrize("seed", range(10))
def test_clean_shot_is_nearly_quiet(seed):
    F = shot(seed, False); assert len({x["frame"] for x in q.analyse(list(F), F.__getitem__)}) <= 4      # 5 % of 80


def test_command_line_on_exr(tmp_path):
    import OpenEXR, json
    F = shot(3, True)
    for t in range(12, 26):
        if t != 24:                                                                     # 24 is missing on disk
            a = np.ascontiguousarray(F[t])
            OpenEXR.File({"type": OpenEXR.scanlineimage}, {"A": a, "matte.anna": a}).write(str(tmp_path / ("a.%04d.exr" % t)))
    arg = [str(tmp_path / "a.%04d.exr"), "--first", "12", "--last", "25", "--out", str(tmp_path / "qc")]
    for extra in ([], ["--channel", "matte.anna"]):
        assert q.main(arg + extra) == 2
        got = {(x["frame"], x["check"]) for x in json.load(open(tmp_path / "qc" / "qc.json"))["flags"]}
        assert {(t, "lost part") for t in range(16, 22)} | {(24, "unreadable")} <= got
    assert q.main([str(tmp_path / "none.%04d.exr"), "--first", "1", "--last", "2"]) == 3
