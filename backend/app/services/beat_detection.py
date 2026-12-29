"""Beat detection for user-uploaded audio + cut-to-beat snapping.

Honest scope: this is a classic energy-flux onset detector with
autocorrelation tempo estimation (no librosa / ML model dependency).
It works well on percussive / clearly pulsed music (the beat-sync
reel case) and degrades gracefully: when no reliable pulse is found
it returns ``beats=[]`` with a reason instead of inventing a grid.

No copyrighted audio is involved: the only input is a file the user
uploaded to their own project (or a synthesized bed).  The app never
fetches trending songs; docs tell the user to upload audio they have
the rights to use, or add licensed audio inside Instagram itself.
"""

from __future__ import annotations

import math
import subprocess
from pathlib import Path
from typing import Any, Optional

SAMPLE_RATE = 22050
HOP = 512            # ~23 ms onset-envelope resolution
MIN_BPM, MAX_BPM = 55.0, 200.0
MAX_ANALYSE_SECONDS = 300.0
# Flux peak lags the audible hit by ~one analysis window.
ONSET_OFFSET = 2048 / SAMPLE_RATE - (HOP / SAMPLE_RATE) / 2


def _decode_pcm(path: str | Path, max_seconds: float) -> Any:
    """Decode any audio file to mono float32 PCM via ffmpeg."""
    import numpy as np

    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path),
         "-t", str(max_seconds), "-ac", "1", "-ar", str(SAMPLE_RATE),
         "-f", "f32le", "-"],
        capture_output=True, timeout=120)
    if proc.returncode != 0 or not proc.stdout:
        raise ValueError(
            "audio decode failed: "
            + proc.stderr.decode("utf-8", "replace")[:300])
    return np.frombuffer(proc.stdout, dtype=np.float32).copy()  # type: ignore[attr-defined]


def onset_envelope(pcm: Any) -> Any:
    """Positive log-energy flux per hop (percussive onsets spike)."""
    import numpy as np

    # 2048-sample window, 512 hop: a bare 512 window beats against
    # low sine tones (window not a multiple of the period) and invents
    # onsets in a soft pad; the longer window does not.
    win = 2048
    n_frames = max(0, (len(pcm) - win) // HOP)
    if n_frames < 8:
        return np.zeros(0, dtype=np.float64)
    idx: Any = (np.arange(win)[None, :]  # type: ignore[index]
                + HOP * np.arange(n_frames)[:, None])  # type: ignore[index]
    frames: Any = pcm[idx].astype(np.float64)  # type: ignore[index]
    energy = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12)
    log_e = np.log(energy + 1e-6)
    flux = np.maximum(0.0, np.diff(log_e, prepend=log_e[0]))
    # Relative flux: a hit after silence and a hit over a loud bed both
    # count; absolute energy alone would miss the second.
    flux = flux * np.minimum(1.0, energy / (np.median(energy) + 1e-9))
    return flux


def _pick_onsets(env: Any) -> list[float]:
    """Adaptive-threshold peak picking on the onset envelope."""
    import numpy as np

    if len(env) < 8 or float(env.max()) <= 0:
        return []
    hop_s = HOP / SAMPLE_RATE
    # Local median + MAD threshold over ~1 s windows.
    win = max(9, int(round(1.0 / hop_s)) | 1)
    pad = win // 2
    padded = np.pad(env, pad, mode="edge")
    med = np.array([np.median(padded[i:i + win])
                    for i in range(len(env))])
    thresh = med + 0.35 * (float(env.max()) - float(np.median(env)))
    min_gap = max(1, int(round(0.22 / hop_s)))  # no beats faster than ~270bpm
    peaks: list[int] = []
    for i in range(1, len(env) - 1):
        if env[i] < thresh[i] or env[i] < env[i - 1] or env[i] < env[i + 1]:
            continue
        if peaks and i - peaks[-1] < min_gap:
            if env[i] > env[peaks[-1]]:
                peaks[-1] = i
            continue
        peaks.append(i)
    # Flux peaks when the analysis window has (almost) filled with the
    # hit, ~one window after the hit entered it; shift back so onset
    # times land on the audible hit, not 80 ms early.
    return [round(i * hop_s + ONSET_OFFSET, 3) for i in peaks]


def _estimate_tempo(env: Any) -> Optional[tuple[float, float]]:
    """Autocorrelation tempo; returns (bpm, confidence 0..1)."""
    import numpy as np

    if len(env) < 16 or float(env.max()) <= 0:
        return None
    # Upsample 4x: at 120 BPM a beat is 21.5 hops, so integer-lag
    # autocorrelation misses the period and locks onto 2x (60 BPM).
    hop_s = HOP / SAMPLE_RATE / 4
    env = np.interp(np.arange((len(env) - 1) * 4 + 1) / 4,
                    np.arange(len(env)), env)
    x = env - env.mean()
    corr: Any = np.correlate(x, x, mode="full")[len(x) - 1:]  # type: ignore[index]
    if corr[0] <= 0:
        return None
    corr = corr / corr[0]  # type: ignore[index]
    lo = int(math.floor((60.0 / MAX_BPM) / hop_s))
    hi = min(len(corr) - 1, int(math.ceil((60.0 / MIN_BPM) / hop_s)))
    if hi <= lo:
        return None
    # Octave errors are the classic failure of plain autocorrelation
    # (2x period correlates as well as the period).  Score each lag
    # with its harmonics (fundamental gets credit for 2x/3x/4x) and a
    # mild log-normal tempo prior centred at 120 BPM.
    lags: Any = np.arange(lo, hi + 1)
    scores: Any = np.zeros(len(lags))
    for j, lag in enumerate(lags):
        total, weight = 0.0, 1.0
        lag_i = int(lag)
        for mult in (1, 2, 3, 4):
            if lag_i * mult < len(corr):
                total += weight * float(corr[lag_i * mult])  # type: ignore[index]
            weight *= 0.5
        bpm = 60.0 / (lag_i * hop_s)
        prior = math.exp(-0.5 * (math.log2(bpm / 120.0) / 0.9) ** 2)
        scores[j] = total * (0.55 + 0.45 * prior)  # type: ignore[index]
    best = int(lags[int(np.argmax(scores))])  # type: ignore[index]
    confidence = float(corr[best])
    if confidence < 0.12:
        return None
    return round(60.0 / (best * hop_s), 1), round(confidence, 3)


def detect_beats(path: str | Path,
                 max_seconds: float = MAX_ANALYSE_SECONDS) -> dict[str, Any]:
    """Detect beats in an audio file.

    Returns ``{bpm, beats, onsets, confidence, method, reason}``.
    ``beats`` is a regular grid at the estimated tempo, phase-aligned
    to the strongest onsets and snapped to a nearby onset when one is
    within 70 ms (real hits are not metronome-exact).
    """
    pcm = _decode_pcm(path, max_seconds)
    duration = len(pcm) / SAMPLE_RATE
    env = onset_envelope(pcm)
    onsets = _pick_onsets(env)
    tempo = _estimate_tempo(env)
    base: dict[str, Any] = {
        "bpm": None, "beats": [], "onsets": onsets, "confidence": 0.0,
        "duration": round(duration, 3),
        "method": "energy-flux onset + autocorrelation tempo",
        "reason": None,
    }
    # Absolute floor: a soft pad's flux is ~0.005 (log-energy), a real
    # percussive hit is >0.5.  Relative thresholds alone invent beats
    # out of pad wobble.
    if tempo is None or len(onsets) < 4 or float(env.max(initial=0)) < 0.08:
        # Do not hand back wobble "onsets" from a soft pad: consumers
        # would treat them as hits (audit P3-12).
        base["onsets"] = []
        base["reason"] = ("koi saaf beat/pulse nahi mila (bahut soft ya "
                          "bina rhythm wala audio); cuts beat par snap "
                          "nahi hue")
        return base
    bpm, confidence = tempo
    period = 60.0 / bpm
    # Phase: offset in [0, period) maximising onset strength on-grid.
    hop_s = HOP / SAMPLE_RATE
    best_phase, best_score = 0.0, -1.0
    for step in range(int(period / hop_s)):
        phase = step * hop_s
        idx = [int(round((phase + k * period) / hop_s))
               for k in range(int(duration / period) + 1)]
        score = float(sum(env[i] for i in idx if 0 <= i < len(env)))
        if score > best_score:
            best_phase, best_score = phase, score
    beats: list[float] = []
    t = best_phase + ONSET_OFFSET
    # Grid only where hits actually are: no invented beats through a
    # silent intro/outro, and a hit at t=0 is a real first beat.
    first_onset, last_onset = onsets[0], onsets[-1]
    while t < first_onset - period / 2:
        t += period
    if first_onset <= 0.07 and t > 0.07:
        beats.append(round(max(0.0, first_onset), 3))
    elif t - period <= 0.07 and first_onset - period <= 0.07:
        # Onset picker t=0 click miss karta hai (pehla analysis
        # window); grid ~0 par extrapolate ho aur shuru me asal
        # energy ho to pehla beat 0 hai (audit P3-12).
        import numpy as np

        head = pcm[:int(0.05 * SAMPLE_RATE)]
        head_rms = float(np.sqrt(np.mean(head.astype(np.float64) ** 2))) \
            if len(head) else 0.0
        body_rms = float(np.sqrt(np.mean(pcm.astype(np.float64) ** 2))) \
            if len(pcm) else 0.0
        if head_rms > 0.05 and head_rms > body_rms:
            beats.append(0.0)
            t = max(t, period)
    while t <= min(duration, last_onset + period / 2):
        snap = min(onsets, key=lambda o: abs(o - t), default=None)
        beat = round(snap if snap is not None
                     and abs(snap - t) <= 0.07 else t, 3)
        if not beats or beat - beats[-1] > period / 2:
            beats.append(beat)
        t += period
    base.update({"bpm": bpm, "beats": beats, "confidence": confidence})
    return base


def snap_boundaries_to_beats(
    durations: list[float], beats: list[float], *,
    min_segment: float = 0.5, max_shift_ratio: float = 0.45,
) -> tuple[list[float], list[dict[str, float]]]:
    """Snap internal cut boundaries to the nearest beat.

    Total duration is preserved exactly (last segment absorbs the
    remainder) so the audio track length never desyncs.  A boundary
    only moves when a beat lies within ``max_shift_ratio`` of the
    shorter neighbouring segment -- wild jumps would destroy the
    pacing curve, so those cuts stay and are reported unsnapped.
    """
    if len(durations) < 2 or not beats:
        return list(durations), []
    bounds = [0.0]
    for d in durations:
        bounds.append(bounds[-1] + d)
    total = bounds[-1]
    report: list[dict[str, float]] = []
    for i in range(1, len(bounds) - 1):
        original = bounds[i]
        nearest = min(beats, key=lambda b: abs(b - original))
        limit = max_shift_ratio * min(durations[i - 1], durations[i])
        lo = bounds[i - 1] + min_segment
        hi = bounds[i + 1] - min_segment
        if abs(nearest - original) <= limit and lo <= nearest <= hi:
            bounds[i] = nearest
            report.append({"boundary": i, "from": round(original, 3),
                           "to": round(nearest, 3), "snapped": 1.0})
        else:
            report.append({"boundary": i, "from": round(original, 3),
                           "to": round(original, 3), "snapped": 0.0})
    snapped = [round(bounds[i + 1] - bounds[i], 3)
               for i in range(len(durations))]
    # Rounding must not drift the total.
    snapped[-1] = round(total - sum(snapped[:-1]), 3)
    return snapped, report
