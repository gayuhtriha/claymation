# Foley organik & miniatur khusus film claymation (numpy + scipy, memakai dsp.py).
# Dipakai bersama sfx_gen.py dan instruments.py di dalam audio/film_audio.py.
import numpy as np
from dsp import SR, TAU, ns, tt, rng, lp, hp, bp, reson, colored, smooth_noise, fades, phase, modal, pan, widen


def clay_squish(r=None, dur=0.28, wet=0.35):
    """Suara plastisin ditekan atau sumbat clay dimasukkan ke lubang kayu."""
    r = r or rng(11)
    t = tt(dur)
    n = len(t)
    nz = colored(n, r, 1.2)
    env = np.clip(t / 0.035, 0, 1) * np.exp(-np.maximum(t - 0.04, 0) / 0.085)
    body = bp(nz, 180, 950, 2) * env * 1.1
    f_sq = 240 + 420 * np.exp(-t / 0.06)
    squelch = np.sin(phase(f_sq)) * np.exp(-t / 0.055) * (0.35 + 0.65 * wet)
    micro = bp(r.standard_normal(n), 1400, 3800, 1) * np.exp(-t / 0.03) * 0.28 * wet
    return fades(body + squelch * 0.6 + micro, 0.002, 0.04)


def mini_wood_tap(r=None, pitch=1.0, dur=0.22):
    """Ketukan kayu miniatur kering (kotak sarang, sangkar kayu kecil, tutup kayu)."""
    r = r or rng(23)
    t = tt(dur)
    f0 = 320.0 * pitch * r.uniform(0.94, 1.06)
    y = modal(dur, [(f0, 1.0, 0.028), (f0 * 2.15, 0.65, 0.016), (f0 * 3.8, 0.35, 0.009)], r, glide=0.05)
    click = bp(r.standard_normal(len(t)), 900, 4200, 1) * np.exp(-t / 0.004) * 0.55
    return fades(y + click, 0.0004, 0.025)


def cloth_rustle(dur, r=None, soft=0.7):
    """Gesekan kain flanel / felt halus saat lengan atau baju boneka clay bergerak."""
    r = r or rng(37)
    n = ns(dur)
    t = np.arange(n) / SR
    env = np.sin(np.pi * np.clip(t / dur, 0, 1)) ** 1.3 * (0.65 + 0.35 * smooth_noise(n, r, 6.0))
    nz = colored(n, r, 0.7)
    y = bp(nz, 450, 2600 + 1200 * (1 - soft), 2) * env * 0.5
    return fades(y, 0.015, 0.04)


def soft_pop(r=None, pitch=1.0, dur=0.16):
    """Letupan lembut untuk gelembung uap clay, tetesan kental, atau objek miniatur muncul."""
    r = r or rng(41)
    t = tt(dur)
    f = (280.0 * pitch) * (1.0 + 1.8 * (1.0 - np.exp(-t / 0.018)))
    y = np.sin(phase(f)) * np.exp(-t / 0.022)
    air = bp(r.standard_normal(len(t)), 700, 2800, 1) * np.exp(-t / 0.01) * 0.25
    return fades(y + air, 0.0005, 0.02)


def bee_buzz(dur, r=None, count=5, f0=195.0):
    """Dengung kawanan lebah miniatur stereo yang hangat dan organik."""
    r = r or rng(53)
    n = ns(dur)
    t = np.arange(n) / SR
    out = np.zeros((2, n))
    for _ in range(count):
        base = f0 * r.uniform(0.88, 1.14)
        drift = 1.0 + 0.05 * smooth_noise(n, r, r.uniform(0.8, 2.2))
        ph = phase(base * drift)
        w = sum((1.0 / k) * np.sin(k * ph + r.uniform(0, TAU)) for k in range(1, 9))
        w = bp(w, 160, 2400, 2) * (0.55 + 0.45 * smooth_noise(n, r, r.uniform(0.4, 1.2)))
        out += pan(w, r.uniform(-0.75, 0.75))
    return fades(out / max(1.0, np.sqrt(count)), 0.25, 0.35)


def room_tone(dur, r=None, level=0.18):
    """Atmosfer ruang studio miniatur / kebun hangat yang sangat lembut di bawah VO."""
    r = r or rng(71)
    n = ns(dur)
    bed = lp(colored(n, r, 1.5), 420, 2) * level
    air = bp(colored(n, r, 0.8), 600, 1800, 1) * (0.04 * level)
    return fades(widen(bed + air, r, ms=14.0, amount=0.7), 0.4, 0.6)
