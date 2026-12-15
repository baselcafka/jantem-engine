"""A quiet generated music bed, made on the spot so nothing is licensed.

Three soft pad voices in a minor chord, a low pulse every half second and a
whisper of noise for air. It is meant to sit far under the speech; the mix in
the render ducks it further whenever somebody is talking.
"""
import os
import sys
import wave

import numpy as np

SR = 44100


def _pad(t, freqs, detune=0.6):
    out = np.zeros_like(t)
    for f in freqs:
        for k, amp in ((1.0, 1.0), (2.0, 0.18), (3.0, 0.07)):
            out += amp * np.sin(2 * np.pi * (f * k) * t + detune * np.sin(2 * np.pi * 0.07 * t))
    return out / (len(freqs) * 1.25)


def make(path, seconds=24.0, root=110.0, seed=7):
    rng = np.random.default_rng(seed)
    n = int(SR * seconds)
    t = np.arange(n) / SR
    chord = [root, root * 1.1892, root * 1.4983, root * 2.0, root * 2.3784]
    bed = 0.30 * _pad(t, chord)
    bed *= 0.65 + 0.35 * np.sin(2 * np.pi * t / 11.0) ** 2
    beat = 0.5
    pulse = np.zeros(n)
    for i in range(int(seconds / beat)):
        s = int(i * beat * SR)
        ln = int(0.12 * SR)
        if s + ln >= n:
            break
        env = np.exp(-np.linspace(0, 9, ln))
        pulse[s:s + ln] += 0.5 * env * np.sin(2 * np.pi * 55 * np.linspace(0, 0.12, ln))
    air = rng.normal(0, 1, n)
    air = np.convolve(air, np.ones(64) / 64, mode="same") * 0.02
    air *= 0.5 + 0.5 * np.sin(2 * np.pi * t / 7.0) ** 2
    mix = bed + pulse * 0.55 + air
    fade = int(0.8 * SR)
    env = np.ones(n)
    env[:fade] = np.linspace(0, 1, fade)
    env[-fade:] = np.linspace(1, 0, fade)
    mix *= env
    peak = float(np.max(np.abs(mix))) or 1.0
    mix = (mix / peak) * 0.55
    left = mix
    right = np.roll(mix, int(0.012 * SR)) * 0.96
    stereo = np.stack([left, right], axis=1)
    pcm = (np.clip(stereo, -1, 1) * 32767).astype(np.int16)
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return path


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    ap.add_argument("--seconds", type=float, default=24.0)
    a = ap.parse_args(argv)
    os.makedirs(os.path.dirname(a.output) or ".", exist_ok=True)
    make(a.output, a.seconds)
    print(a.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
