"""PCM16 duration, RMS activity and frame-to-subtitle utilities."""
from __future__ import annotations
from array import array
from fractions import Fraction
import math
from pathlib import Path
import sys
import wave


def ceil_frames(seconds: Fraction, fps: Fraction) -> int:
    return math.ceil(seconds * fps)


def frame_envelope(energy,rate,fps):
    """Smoothed frame RMS for motion, not an emotion/laughter classifier."""
    count=math.ceil(Fraction(len(energy),rate)*fps)
    rms=[]
    for f in range(count):
        a=round(Fraction(f*rate,1)/fps);b=min(len(energy),round(Fraction((f+1)*rate,1)/fps))
        window=energy[a:b]
        rms.append(math.sqrt(sum(window)/len(window)) if window else 0)
    ordered=sorted(rms);reference=max(.025,ordered[min(len(ordered)-1,round(len(ordered)*.9))])
    previous=0;result=[]
    for value in rms:
        target=max(0,min(1,(value-.004)/(reference-.004)))
        tau=.055 if target>previous else .14
        previous+=(target-previous)*(1-math.exp(-1/(float(fps)*tau)))
        result.append(round(previous,5))
    return result


def read_pcm(path: Path) -> tuple[int, int, list[float]]:
    with wave.open(str(path), "rb") as wav:
        if wav.getsampwidth() != 2 or wav.getnchannels() not in (1, 2):
            raise ValueError(f"Use PCM16 mono/stereo WAV: {path}")
        rate, channels, count = wav.getframerate(), wav.getnchannels(), wav.getnframes()
        raw = wav.readframes(count)
    if not count or rate <= 0 or len(raw) != count * channels * 2:
        raise ValueError(f"Empty or incomplete WAV: {path}")
    samples = array("h", raw)
    if sys.byteorder != "little":
        samples.byteswap()
    # Per-sample RMS across channels avoids cancellation for opposite stereo phases.
    mono_energy = [sum((samples[i + c] / 32768) ** 2 for c in range(channels)) / channels
                   for i in range(0, len(samples), channels)]
    return rate, count, mono_energy


def mouth_intervals(energy: list[float], rate: int, fps: Fraction,
                    open_db: float = -38, close_db: float = -44,
                    close_hold_ms: int = 100) -> list[list[int]]:
    """Heuristic RMS activity, not phoneme alignment or semantic speech detection."""
    size = max(1, round(rate * 0.02))
    windows = [(i, 10 * math.log10(max(sum(energy[i:i + size]) / len(energy[i:i + size]), 1e-12)))
               for i in range(0, len(energy), size)]
    opened = False
    start = low = None
    result = []
    for sample, db in windows:
        if not opened and db >= open_db:
            opened, start, low = True, sample, None
        elif opened:
            if db < close_db:
                low = sample if low is None else low
                if (sample - low) * 1000 >= close_hold_ms * rate:
                    a = math.floor(Fraction(start, rate) * fps)
                    b = ceil_frames(Fraction(low, rate), fps)
                    if b > a:
                        result.append([a, b])
                    opened, start, low = False, None, None
            else:
                low = None
    if opened:
        end = low if low is not None else len(energy)
        a, b = math.floor(Fraction(start, rate) * fps), ceil_frames(Fraction(end, rate), fps)
        if b > a:
            result.append([a, b])
    # Quantization may make neighboring intervals touch. Merge them deterministically.
    merged = []
    for a, b in result:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return merged


def srt_time(frame: int, fps: Fraction) -> str:
    ms = round(Fraction(frame * 1000, 1) / fps)
    seconds, milli = divmod(ms, 1000)
    minutes, second = divmod(seconds, 60)
    hour, minute = divmod(minutes, 60)
    return f"{hour:02d}:{minute:02d}:{second:02d},{milli:03d}"


