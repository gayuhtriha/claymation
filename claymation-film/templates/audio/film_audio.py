# Soundtrack of the Vasa short (16:9 test): original score + synthesized SFX + the Indonesian voice-over, all timed to
# the picture constants of src/videos/vasa/story.ts (mirrored below; change them together). Own synthesis only
# (dsp.py / instruments.py / sfx_gen.py from the cartoon-3d-short kit). Mix: voice untouched, music ~10 LU under the
# voice and ducked -3 dB while she speaks, SFX bus ~14 LU under the voice, look-ahead limiter at -1.2 dBTP.
# Writes audio/out/mix.wav (48 kHz stereo 24-bit, exactly TOTAL / 30 s), stems and cues.md.
import os
import json
import numpy as np
from scipy import signal
from dsp import (SR, ns, rng, pan, place, fades, dbg, make_ir, convolve_st, integrated, true_peak, lp, hp, bp, st, read_wav, write_wav,
                 colored, smooth_noise)
import instruments as I
import sfx_gen as X

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(HERE, "out")
os.makedirs(OUT, exist_ok=True)

FPS, TOTAL = 30, 2705
DUR = TOTAL / FPS
N = ns(DUR)
F = I.m2f
R0 = rng(1628)
def R():
    return rng(int(R0.integers(1 << 30)))

# ---------------- picture constants (story.ts / cast.ts) ----------------
SHOT_A = {1: 0, 2: 148, 3: 203, 4: 262, 5: 320, 6: 499, 7: 632, 8: 795, 9: 890, 10: 978, 11: 1100, 12: 1325, 13: 1395, 14: 1465,
          15: 1545, 16: 1650, 17: 1765, 18: 1810, 19: 2085, 20: 2320, 21: 2440}
FLASH = 146 / FPS
RUNS = [26.55, 27.6, 28.75, 29.95, 31.0, 31.95]
RUN_DUR, STOP_T = 0.75, 32.62
SALUTE = [45.0, 45.17, 45.34, 45.51, 45.68]
GUST1, GUST2, FLOOD_T = 46.68, 51.22, 52.25
SINK_T0, SINK_T1 = 55.4, 59.0
STONE_ON, POKE, FLIP = 64.55, 67.24, 68.0
CUTS = [78, 146, 438, 499, 627, 725, 795, 890, 978, 1043, 1100, 1204, 1258, 1325, 1395, 1510, 1545, 1598, 1650, 1765, 1810, 1902,
        2085, 2160, 2218, 2276, 2320, 2440, 2548]

cues = []
def cue(t, what):
    cues.append((t, what))

# =====================================================================================================================
# MUSIC: an original fanfare theme in D major (100 bpm), a deadpan sad brass fall, a rocking pizzicato test, the voyage
# reprise, gust tremolos, a sinking chromatic descent, a toy-box tune for the kid, a pompous court, the warm finale.
# =====================================================================================================================
class Band:
    def __init__(self):
        self.tr = {}
    def add(self, name, x, t, p=0.0, g=1.0):
        if name not in self.tr:
            self.tr[name] = np.zeros((2, N))
        place(self.tr[name], pan(x, p) if np.ndim(x) == 1 else x, t, g)

B = Band()
def TR(hz, depth=0.3):
    return lambda t: 1 - depth * (0.5 + 0.5 * np.sin(2 * np.pi * hz * t))
Q = 0.6
# theme: (beat offset in quarters, length in quarters, midi)
THEME = [(0, 1, 74), (1, 1, 78), (2, 2, 81),
         (4, 1, 83), (5, .5, 81), (5.5, .5, 79), (6, 1, 78), (7, 1, 76),
         (8, 1, 74), (9, 1, 78), (10, 1, 81), (11, 1, 86),
         (12, 2, 85), (14, 2, 81),
         (16, 1, 83), (17, 1, 81), (18, 1, 79), (19, 1, 83),
         (20, 1, 81), (21, 1, 78), (22, 2, 74),
         (24, 1, 76), (25, 1, 79), (26, .5, 78), (26.5, .5, 76), (27, 1, 74),
         (28, 4, 74)]
CHORDS = ["D", "G", "D", "A", "G", "D", "A7", "D"]  # one per bar
CH = {"D": [50, 57, 62, 66], "G": [43, 55, 59, 62], "A": [45, 57, 61, 64], "A7": [45, 55, 61, 64], "Bm": [47, 54, 59, 62],
      "Dm": [50, 57, 62, 65], "Bb": [46, 53, 58, 62], "Gm": [43, 55, 58, 62], "E": [40, 56, 59, 64]}

def theme(t0, bars, vel=0.75, q=Q, lead="horn", band=True, glock=False):
    lo, hi = min(bars), max(bars)
    for (b, d, m) in THEME:
        bar = int(b // 4) + 1
        if bar < lo or bar > hi:
            continue
        t = t0 + (b - (lo - 1) * 4) * q
        B.add("lead", I.brass(F(m), d * q * 0.92, vel, R(), kind=lead), t, 0.05)
        if glock:
            B.add("glock", I.glock(F(m + 12), 0.5, R()), t, 0.3)
    if band:
        for bar in bars:
            c = CH[CHORDS[bar - 1]]
            tb = t0 + (bar - lo) * 4 * q
            for k in range(4):
                if k % 2 == 0:
                    B.add("low", I.brass(F(c[0] - 12 if c[0] > 45 else c[0]), q * 0.8, 0.65, R(), kind="tuba"), tb + k * q, -0.1)
                else:
                    for m in c[1:]:
                        B.add("horns", I.brass(F(m), q * 0.45, 0.42, R(), kind="horn"), tb + k * q, 0.25)
            B.add("perc", I.timpani(F(c[0] - 12 if c[0] > 45 else c[0]), 0.55, R(), dur=1.4), tb, 0.0)
            for k in range(8):
                B.add("perc", I.snare(0.22 + 0.12 * (k % 2 == 0), R(), dur=0.2), tb + k * q / 2, 0.15)

# 1 pride (0 - 14.6): fanfare bars 1-6, crash on the flash, glock sparkle on the sculptures
theme(0.15, range(1, 7), vel=0.78, glock=False)
B.add("perc", I.cymbal(0.7, R(), 2.8), FLASH, 0.0)
for k, m in enumerate([86, 90, 93, 98, 93, 98, 102]):
    B.add("glock", I.glock(F(m), 0.55, R()), 8.68 + k * 0.09, 0.35)
cue(0.15, "music: fanfare theme (D major, 100 bpm), bars 1-6")
# 2 irony: pride stops on "Tapi ironisnya", a held low chord, then the sad brass fall on "tenggelam"
B.add("pad", I.pad([F(50), F(57), F(62)], 2.1, 0.5, R(), att=0.3, rel=0.6), 14.62)
for k, m in enumerate([64, 63, 62, 61]):
    B.add("lead", I.brass(F(m), 0.42 if k < 3 else 1.3, 0.62, R(), kind="tuba", fall=-1.2 if k == 3 else 0.0), 16.66 + k * 0.45, -0.05)
B.add("pad", I.pad([F(38), F(45), F(53)], 3.4, 0.38, R(), att=0.9, rel=1.2, warm=600), 18.4)
cue(16.66, "music: sad brass fall on 'tenggelam'")
# 3 the test: rocking pizzicato in B minor, timpani on every run, dead stop at the halt
t = 21.1
while t < STOP_T - 0.05:
    i = int(round((t - 21.1) / 0.3))
    m = [47, 54, 59, 54, 50, 54][i % 6] + (12 if i % 12 >= 6 else 0)
    v = 0.45 + 0.35 * min(1, max(0, (t - 24) / 8))
    B.add("pizz", I.pluck(F(m), v, R(), dur=0.6, bright=0.45), t, -0.25 if i % 2 else 0.25)
    t += 0.3
for k, tr in enumerate(RUNS):
    B.add("perc", I.timpani(F(38 + (k % 2) * 7), 0.45 + 0.08 * k, R(), dur=1.6), tr + RUN_DUR * 0.8, 0.0)
B.add("pad", I.pad([F(59), F(62), F(66)], STOP_T - 24.4, 0.3, R(), att=2.5, rel=0.08, trem=TR(7.0)), 24.4)
B.add("lead", I.brass(F(57), 0.28, 0.9, R(), kind="stab"), 32.70, 0.0)
B.add("lead", I.brass(F(50), 0.28, 0.9, R(), kind="stab"), 32.70, 0.0)
B.add("perc", I.cymbal(0.5, R(), 0.5), 32.70, 0.0)
cue(21.1, "music: rocking pizzicato test, timpani on every run; stop stab at 32.70")
# shrug (Namun) + 'sail anyway' trumpet call
for k, m in enumerate([43, 38]):
    B.add("pizz", I.pluck(F(m), 0.75, R(), dur=0.9, bright=0.3), 34.95 + k * 0.55, 0.0)
B.add("lead", I.brass(F(69), 0.22, 0.7, R(), kind="horn"), 36.25, 0.1)
B.add("lead", I.brass(F(74), 0.6, 0.75, R(), kind="horn"), 36.5, 0.1)
# 4 the departure: theme reprise, full band, until the first gust
theme(37.45, range(1, 5), vel=0.8, glock=True)
cue(37.45, "music: theme reprise (departure)")
# 5 gusts: tremolo strings, a hopeful chord when she rights herself, tremolo again
B.add("pad", I.pad([F(47), F(54), F(59), F(62)], 3.6, 0.5, R(), att=0.25, rel=0.4, trem=TR(9.0)), 46.6)
B.add("pad", I.pad([F(50), F(57), F(62), F(66)], 1.0, 0.55, R(), att=0.15, rel=0.3), 50.28)
B.add("lead", I.brass(F(74), 0.8, 0.55, R(), kind="soft"), 50.3, 0.1)
B.add("pad", I.pad([F(46), F(53), F(58), F(61)], 2.6, 0.55, R(), att=0.2, rel=0.4, trem=TR(10.0)), 51.2)
# 6 sinking: chromatic descent in the low brass over a timpani roll, crash, then silence for the deadpan
for k, m in enumerate([50, 49, 48, 47, 46, 45, 44, 43]):
    B.add("low", I.brass(F(m), 0.8, 0.7, R(), kind="tuba"), 52.3 + k * 0.82, -0.1)
    B.add("horns", I.brass(F(m + 12), 0.8, 0.4, R(), kind="horn"), 52.3 + k * 0.82, 0.2)
for (tt_, v) in I.snare_roll(55.4, 58.3, 0.2, 0.7, R(), rate=22.0):
    B.add("perc", I.timpani(F(38), v * 0.5, R(), dur=0.5), tt_, 0.0)
B.add("perc", I.cymbal(0.65, R(), 2.4), 58.3, 0.0)
B.add("low", I.brass(F(38), 1.6, 0.7, R(), kind="tuba", fall=-2.0), 58.3, 0.0)
cue(52.3, "music: sinking chromatic descent; crash 58.3; silence 59.2-60.6")
# 7 the kid: a toy-box tune (music box + pizz), a glock slide on the flip, a happy button
KID_Q = 0.25
kid_tune = [74, 78, 81, 78, 79, 76, 74, 76, 78, 81, 83, 81, 79, 78, 76, 74]
for k in range(32):
    tk = 60.7 + k * KID_Q * 1.0
    if tk > FLIP - 0.1:
        break
    m = kid_tune[k % 16]
    B.add("box", I.musicbox(F(m + 12), 0.55, R(), dur=1.0), tk, 0.2)
    if k % 2 == 0:
        B.add("pizz", I.pluck(F([50, 55, 57, 50][(k // 4) % 4]), 0.45, R(), dur=0.5, bright=0.35), tk, -0.2)
t = 60.7 + 32 * KID_Q
for k in range(16):
    tk = 64.7 + k * KID_Q
    if tk > FLIP - 0.1:
        break
    B.add("box", I.musicbox(F(kid_tune[(k + 4) % 16] + 12), 0.5, R(), dur=1.0), tk, 0.2)
for k in range(10):
    B.add("glock", I.glock(F(98 - k * 2), 0.45, R(), dur=0.5), FLIP + k * 0.035, 0.0)
for k, m in enumerate([74, 81]):
    B.add("box", I.musicbox(F(m + 12), 0.65, R(), dur=1.2), 68.85 + k * 0.22, 0.1)
cue(60.7, "music: toy-box tune for the kid; glock slide on the flip 68.0")
# 8 the court: pompous minor chords, timpani on the demand, a lone bell for the dead shipwright, the king's sting
for k, c in enumerate(["Dm", "Bb", "Gm", "A"]):
    for m in CH[c]:
        B.add("horns", I.brass(F(m - 12 if m > 60 else m), 0.55 * 1.6, 0.5, R(), kind="soft"), 69.6 + k * 0.62, 0.0)
B.add("perc", I.timpani(F(38), 0.8, R()), 70.0, 0.0)
B.add("perc", I.timpani(F(38), 0.85, R()), 70.94, 0.0)
B.add("glock", I.glock(F(74), 0.6, R(), dur=2.5), 72.85, 0.0)
B.add("pad", I.pad([F(50), F(53), F(57)], 3.0, 0.4, R(), att=1.2, rel=0.3, trem=TR(6.0)), 73.3)
B.add("lead", I.brass(F(57), 0.35, 0.8, R(), kind="tuba"), 76.22, 0.0)
B.add("lead", I.brass(F(56), 1.2, 0.8, R(), kind="tuba", fall=-1.5), 76.6, 0.0)
cue(69.6, "music: pompous court; timpani 70.0 / 70.94; bell 72.85; sting 76.22")
# 9 finale: wonder (pad + glock) for "333 tahun", then the theme, warm and full, to a final cadence
B.add("pad", I.pad([F(50), F(57), F(62), F(66)], 2.6, 0.45, R(), att=0.8, rel=0.5), 77.5)
for k, m in enumerate([74, 78, 81, 86, 81, 78]):
    B.add("glock", I.glock(F(m + 12), 0.45, R()), 77.6 + k * 0.38, 0.25)
theme(80.05, range(1, 5), vel=0.78, glock=True)
for m in CH["D"]:
    B.add("horns", I.brass(F(m), 1.8, 0.6, R(), kind="horn"), 89.65 - 0.05, 0.0)
B.add("low", I.brass(F(38), 1.8, 0.7, R(), kind="tuba"), 89.6, 0.0)
for (tt_, v) in I.snare_roll(88.9, 89.6, 0.2, 0.6, R(), rate=24.0):
    B.add("perc", I.timpani(F(38), v * 0.5, R(), dur=0.4), tt_, 0.0)
B.add("perc", I.cymbal(0.6, R(), 2.0), 89.6, 0.0)
cue(80.05, "music: finale theme; final cadence 89.6")

# =====================================================================================================================
# SFX
# =====================================================================================================================
S = {}
def sfx(name, x, t, p=0.0, g=1.0):
    if name not in S:
        S[name] = np.zeros((2, N))
    place(S[name], pan(x, p) if np.ndim(x) == 1 else x, t, g)

def env_cut(x, fin=0.3, fout=0.6):
    x = np.array(x, float)
    n = x.shape[-1]
    e = np.ones(n)
    a, b = min(n, ns(fin)), min(n, ns(fout))
    e[:a] = np.linspace(0, 1, a)
    e[n - b:] *= np.linspace(1, 0, b)
    return x * e

def cannon(r):
    d = 2.6
    t = np.arange(ns(d)) / SR
    thump = np.sin(2 * np.pi * np.cumsum(30 + 50 * np.exp(-t / 0.08)) / SR) * np.exp(-t / 0.35)
    burst = lp(r.standard_normal(len(t)), 900, 2) * np.exp(-t / 0.18) * 0.8
    crack = hp(r.standard_normal(len(t)), 2500) * np.exp(-t / 0.012) * 0.6
    rumble = lp(r.standard_normal(len(t)), 140, 2) * np.exp(-t / 1.1) * 0.9
    return fades(thump * 1.3 + burst + crack + rumble, 0.0005, 0.2)

def thock(r, f=180.0, d=0.25):
    t = np.arange(ns(d)) / SR
    y = np.sin(2 * np.pi * f * t * (1 + 0.3 * np.exp(-t / 0.01))) * np.exp(-t / 0.05) + bp(r.standard_normal(len(t)), 300, 2500, 1) * np.exp(-t / 0.008) * 0.5
    return fades(y, 0.0003, 0.03)

def plop(r):
    d = 0.5
    t = np.arange(ns(d)) / SR
    y = np.sin(2 * np.pi * np.cumsum(500 + 900 * (1 - np.exp(-t / 0.03))) / SR) * np.exp(-t / 0.05)
    y += bp(r.standard_normal(len(t)), 800, 5000, 1) * np.exp(-t / 0.06) * 0.5
    return fades(y, 0.0005, 0.05)

def crowd(dur, r, voices=14, base=(110, 230), level=1.0):
    out = np.zeros((2, ns(dur)))
    for k in range(voices):
        b = r.uniform(*base)
        x = X.babble(dur, rng(int(r.integers(1 << 30))), b, r.uniform(0.95, 1.15), rate=r.uniform(3.5, 5.0), active=r.uniform(0.5, 0.8))
        out += pan(x, r.uniform(-0.8, 0.8))
    return out * level / np.sqrt(voices)

def cheer(t, dur, r, n=18, g=1.0):
    for k in range(n):
        rr = rng(int(r.integers(1 << 30)))
        sfx("crowd", X.hurrah(rr, rr.uniform(110, 260), rr.uniform(0.95, 1.2), kid=k % 6 == 0), t + rr.uniform(0, dur * 0.6), rr.uniform(-0.8, 0.8), g * rr.uniform(0.5, 1.0))
    sfx("crowd", X.applause(dur, R(), people=30), t + 0.1, 0.0, 0.7 * g)

def gasp(t, r, n=14, g=1.0):
    for k in range(n):
        rr = rng(int(r.integers(1 << 30)))
        sfx("crowd", X.whoa(rr), t + rr.uniform(0, 0.35), rr.uniform(-0.8, 0.8), g * rr.uniform(0.5, 1.0))

r = R()
# ambience: harbour water everywhere outdoors, breeze, a murmuring crowd on the quay scenes, flags and rigging
out_spans = [(0, 69.5 - 0.2), (77.0, 81.5)]
for a, b in out_spans:
    sfx("amb", env_cut(X.water_bed(b - a, R(), close=0.35, slosh_rate=0.5), 0.4, 0.6), a, 0.0, 0.6)
    sfx("amb", env_cut(X.breeze(b - a, R(), level=0.8, gust=0.12), 0.4, 0.6), a, 0.0, 0.5)
for a, b, lv in [(0, 14.6, 0.5), (37.0, 59.1, 0.7), (60.3, 69.4, 0.25)]:
    sfx("crowd", env_cut(crowd(b - a, R(), voices=12, level=lv), 0.5, 0.8), a)
sfx("amb", env_cut(X.flag_flutter(14.0, R()), 0.3, 0.5), 0.0, 0.3, 0.35)
sfx("amb", env_cut(X.flag_flutter(20.0, R()), 0.5, 0.8), 37.4, -0.3, 0.45)
for tc in [1.2, 5.6, 11.5, 22.1, 24.0]:
    sfx("wood", X.creak(1.1, R(), rate0=90, rate1=150), tc, -0.3, 0.35)
# whooshes on the big cuts
for f in CUTS:
    sfx("whoosh", X.whoosh(0.5, R(), peak=0.6, tail=0.2), f / FPS - 0.35, 0.0, 0.45)
sfx("whoosh", X.whoosh(1.2, R(), peak=0.45), FLASH - 0.6, 0.0, 0.8)
sfx("whoosh", X.whoosh(3.0, R(), peak=0.5, f_lo=200, f_hi=1400), 2600 / FPS, 0.0, 0.6)
cue(FLASH, "flash: whoosh + crash")
# shot 3: twelve gunport lids thock open in a ripple, the guns rumble out
for k in range(12):
    tk = 7.08 + 0.9 * (k / 12) * 0.6 + 0.04
    sfx("wood", thock(R(), 160 + 20 * (k % 3)), tk, -0.6 + k * 0.1, 0.7)
sfx("wood", X.rattle(1.0, R(), density=40, heavy=True), 7.55, 0.0, 0.6)
cue(7.08, "gunport lids open (ripple), guns run out 7.55")
# shot 5: the envoys' 'whoa'
gasp(13.2, R(), n=3, g=0.7)
# shot 6: the wreck - gulls, lapping, a creak of the last mast
sfx("wood", X.creak(1.6, R(), rate0=70, rate1=110), 17.0, 0.2, 0.5)
# shots 7-10: the test - creaks on "tanda bahaya", boots on every run, the hull groaning bigger each roll, the halt
sfx("wood", X.creak(1.4, R(), rate0=80, rate1=140), 23.2, -0.2, 0.7)
for k, tr in enumerate(RUNS):
    rr = R()
    for j in range(36):
        sfx("feet", X.boot(rr, hard=0.8), tr + rr.uniform(0, RUN_DUR), rr.uniform(-0.7, 0.7), 0.35)
    sfx("wood", X.creak(1.2, R(), rate0=70 - 4 * k, rate1=120 + 10 * k, scale=1.0 + 0.1 * k), tr + 0.6, 0.0, 0.5 + 0.08 * k)
cue(26.55, "boots on the deck x6 runs, hull groans grow")
gasp(32.7, R(), n=6, g=0.6)
# shot 11: the cheer of thousands on "ribuan orang"
cheer(40.15, 3.5, R(), n=20, g=0.9)
cue(40.15, "crowd cheer")
# shot 12: the salute
for k, ts in enumerate(SALUTE):
    sfx("boom", cannon(R()), ts, -0.3 + 0.15 * k, 1.0)
cue(SALUTE[0], "salute: five cannons")
cheer(45.9, 1.6, R(), n=8, g=0.6)
# gusts: wind swell + whoosh, sails cracking full, the hull creaks, the crowd gasps
for tg in [GUST1, GUST2]:
    sfx("wind", X.breeze(2.6, R(), level=2.2, gust=0.5, bright=1400), tg - 0.6, 0.0, 0.9)
    sfx("wind", X.whoosh(1.6, R(), peak=0.5, f_lo=200, f_hi=1600, width=1.0), tg - 0.4, 0.0, 0.8)
    sfx("wood", X.creak(1.5, R(), rate0=60, rate1=120, scale=1.2), tg + 0.9, 0.0, 0.8)
gasp(47.6, R(), n=10, g=0.8)
cheer(50.3, 1.4, R(), n=10, g=0.6)
gasp(51.6, R(), n=12, g=0.9)
# flooding: water rushing in, the sinking: timber groans, the big splash, bubbles
sfx("water", env_cut(X.water_bed(SINK_T1 - FLOOD_T + 1.0, R(), close=1.5, slosh_rate=2.0), 0.2, 0.8), FLOOD_T, 0.0, 1.0)
sfx("water", X.splash_big(R()), FLOOD_T + 0.05, 0.0, 0.6)
sfx("wood", X.timber_tear(R(), dur=1.4), 55.6, 0.0, 0.7)
sfx("wood", X.creak(2.0, R(), rate0=50, rate1=90, scale=1.4), 56.4, 0.0, 0.8)
sfx("water", X.splash_big(R()), SINK_T1 - 1.3, 0.0, 1.0)
sfx("water", X.bubbles(2.8, R(), rate=30), SINK_T1 - 0.6, 0.0, 0.6)
gasp(58.85, R(), n=14, g=1.0)
cue(FLOOD_T, "water in; sinking 55.4-59.0; splash 57.7; gasp 58.85")
# the kid: stone clack on the mast head, the poke, the plop of the capsized boat, little drips
sfx("toy", thock(R(), 420, 0.15), STONE_ON, 0.1, 0.6)
sfx("toy", thock(R(), 600, 0.1), POKE, 0.0, 0.5)
sfx("toy", plop(R()), FLIP, 0.1, 0.8)
sfx("toy", X.bubbles(0.8, R(), rate=12, f_lo=800, f_hi=3000), FLIP + 0.1, 0.1, 0.5)
# the court: the king's fist on the table, paper shuffle
sfx("wood", thock(R(), 110, 0.35), 70.02, 0.0, 0.9)
sfx("wood", thock(R(), 105, 0.35), 70.96, 0.0, 0.9)
# 1961: water streaming off the hull, winches
sfx("water", env_cut(X.water_bed(3.0, R(), close=1.8, slosh_rate=3.0), 0.3, 0.8), 79.3, 0.0, 1.0)
sfx("water", X.splash_big(R()), 79.6, 0.0, 0.6)
sfx("wood", X.chain_groan(3.0, R(), 0.3, 0.9), 78.5, 0.2, 0.5)
cheer(80.7, 1.5, R(), n=6, g=0.5)
# the museum: indoor crowd murmur, footsteps, a camera click
mus = convolve_st(crowd(DUR - 81.2, R(), voices=14, level=0.6).mean(0), make_ir(1.8, 3, pre=0.02, hf=1.2))[:, :ns(DUR - 81.2)]
sfx("crowd", env_cut(mus, 0.4, 1.5), 81.2)
rr = R()
for k in range(30):
    sfx("feet", X.stroll_step(rr), 81.4 + k * 0.29 + rr.uniform(0, 0.08), rr.uniform(-0.6, 0.6), 0.25)
for tcl in [83.0, 84.4, 86.2]:
    sfx("toy", X.clink(R(), f0=3500, dur=0.05), tcl, 0.4, 0.4)

# =====================================================================================================================
# MIX
# =====================================================================================================================
def load_voice():
    v, sr = read_wav(os.path.join(ROOT, "voice", "voice.wav"))
    v = v.mean(0)
    if sr != SR:
        g = np.gcd(sr, SR)
        v = signal.resample_poly(v, SR // g, sr // g)
    out = np.zeros(N)
    out[: min(N, len(v))] = v[:N]
    return st(out)

def limiter(x, ceil_db=-1.2, look=0.003, rel=0.08):
    c = dbg(ceil_db)
    peak = np.max(np.abs(x), axis=0)
    lk = ns(look)
    pk = np.maximum.accumulate(np.concatenate([peak[lk:], np.zeros(lk)])[::-1])[::-1] if False else ndimax(peak, lk)
    g = np.minimum(1.0, c / np.maximum(pk, 1e-9))
    a = np.exp(-1.0 / (rel * SR))
    gs = np.empty_like(g)
    cur = 1.0
    for i in range(len(g)):
        cur = g[i] if g[i] < cur else g[i] + (cur - g[i]) * a
        gs[i] = cur
    return x * gs

def ndimax(p, w):
    from scipy.ndimage import maximum_filter1d
    return maximum_filter1d(p, size=2 * w + 1, mode="nearest")

words = json.load(open(os.path.join(ROOT, "voice", "words.json"), encoding="utf-8"))
def duck_curve(depth=-3.0, pre=0.08, post=0.15):
    g = np.zeros(N)
    for w in words:
        a, b = ns(max(0, w["s"] - pre)), ns(min(DUR, w["e"] + post))
        g[a:b] = 1
    k = ns(0.12)
    g = np.convolve(g, np.ones(k) / k, mode="same")
    return dbg(depth * g)

voice = load_voice()
Lv = integrated(voice)
hall = make_ir(1.4, 5, pre=0.016, hf=1.4)
music = sum(B.tr.values())
music = music + 0.22 * convolve_st(music.mean(0), hall)[:, :N]
music = hp(music, 35, 2)
music *= dbg((Lv - 8.0) - integrated(music))
music *= duck_curve(-3.0)[None, :]
# silence the music across the deadpan beat after the sinking crash tail and before the kid
gate = np.ones(N); a, b = ns(59.3), ns(60.6); gate[a:b] = 0; gate[ns(59.0):a] = np.linspace(1, 0, a - ns(59.0))
music *= gate[None, :]
sfxbus = sum(S.values())
sfxbus = hp(sfxbus, 28, 2)
sfxbus *= dbg((Lv - 14.0) - integrated(sfxbus))
mix = voice + music + sfxbus
mix = limiter(mix)
fi, fo = ns(0.02), ns(1.2)
mix[:, :fi] *= np.linspace(0, 1, fi); mix[:, -fo:] *= np.linspace(1, 0, fo)
write_wav(os.path.join(OUT, "mix.wav"), mix)
write_wav(os.path.join(OUT, "stem_voice.wav"), voice)
write_wav(os.path.join(OUT, "stem_music.wav"), music)
write_wav(os.path.join(OUT, "stem_sfx.wav"), sfxbus)
rep = {"voice_LUFS": round(Lv, 2), "music_LUFS": round(integrated(music), 2), "sfx_LUFS": round(integrated(sfxbus), 2),
       "mix_LUFS": round(integrated(mix), 2), "mix_dBTP": round(float(true_peak(mix)), 2), "seconds": N / SR}
with open(os.path.join(OUT, "cues.md"), "w", encoding="utf-8") as f:
    f.write("# Vasa short - sound cues\n\n")
    for t_, w in sorted(cues):
        f.write(f"- {t_:6.2f} s  {w}\n")
    f.write("\n## Loudness\n\n" + json.dumps(rep, indent=1) + "\n")
print(json.dumps(rep))
