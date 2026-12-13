"""릴스 배경음악 — 음성 없이 무료 음악만 (2026-12-13 사용자 지시).

인스타 인기 음악 카탈로그는 자동 게시(인스타그램 로그인 방식)에서 붙일 수 없어,
저작권 걱정 없는 음악을 영상 파일에 직접 넣는다.

풀(pool)은 코드로 생성하는 오리지널 코드 패드 4곡이다. 외부 음원을 내려받지
않으므로 라이선스 분쟁이 없고, 생성 결과물은 CC0로 취급한다. 곡은 제목 등
seed로 무작위(결정적) 선택하고, 선택한 곡과 라이선스를 묶음 검수 파일에
기록한다. 생성이 실패하면 무음 AAC로 폴백한다.
"""
from __future__ import annotations

import hashlib
import math
import struct
import wave
from pathlib import Path

# 곡 이름, 코드 진행(Hz, 4코드), 템포(코드당 초)
TRACKS = [
    {"name": "sage-morning-pad", "chords": [(261.63, 329.63, 392.00), (220.00, 261.63, 329.63),
                                            (174.61, 220.00, 261.63), (196.00, 246.94, 293.66)]},
    {"name": "soft-window-pad", "chords": [(293.66, 369.99, 440.00), (246.94, 293.66, 369.99),
                                           (196.00, 246.94, 293.66), (220.00, 277.18, 329.63)]},
    {"name": "warm-kitchen-pad", "chords": [(220.00, 277.18, 329.63), (174.61, 220.00, 261.63),
                                            (196.00, 246.94, 293.66), (164.81, 220.00, 261.63)]},
    {"name": "quiet-park-pad", "chords": [(246.94, 311.13, 369.99), (196.00, 246.94, 293.66),
                                          (164.81, 207.65, 246.94), (185.00, 233.08, 277.18)]},
]
LICENSE = "CC0 1.0 (code-generated original pad, no external recording)"
SOURCE = "insta_auto/music.py TRACKS pool"
VOLUME = 0.12  # 낮은 볼륨: 화면 글씨가 주인공


def pick_track(seed: str | None = None) -> dict:
    """seed(제목 등)로 풀에서 무작위 선택. 같은 seed는 같은 곡."""
    if not seed:
        import random
        return random.choice(TRACKS)
    idx = int(hashlib.sha256(seed.encode("utf-8")).hexdigest(), 16) % len(TRACKS)
    return TRACKS[idx]


def track_record(seed: str | None = None) -> dict:
    """묶음 검수 파일에 기록할 곡·라이선스 정보."""
    t = pick_track(seed)
    return {"track": t["name"], "license": LICENSE, "source": SOURCE, "volume": VOLUME, "voice": False}


def write_music_bed(path: Path, seconds: float, seed: str | None = None) -> dict:
    """코드 패드 WAV(48kHz 스테레오)를 쓰고 곡 정보를 반환한다."""
    track = pick_track(seed)
    rate = 48000
    total = int(rate * seconds)
    chord_len = rate * 3  # 코드당 3초, 장면 전환과 맞춤
    frames = bytearray()
    for n in range(total):
        t = n / rate
        chord = track["chords"][(n // chord_len) % len(track["chords"])]
        pos = (n % chord_len) / chord_len
        env = min(1.0, pos * 6) * min(1.0, (1 - pos) * 6 + 0.2)
        fade = min(1.0, t / 0.4) * min(1.0, max(0.0, (seconds - t) / 0.8))
        sample = 0.0
        for i, freq in enumerate(chord):
            sample += math.sin(2 * math.pi * freq * t) / (i + 2)
            sample += 0.35 * math.sin(2 * math.pi * freq * 2 * t) / (i + 2)
        # 코드 루트 아르페지오 한 음씩, 작게
        arp_freq = chord[int(t * 2) % len(chord)] * 2
        arp_env = max(0.0, 1.0 - (t * 2 % 1.0))
        sample += 0.25 * arp_env * math.sin(2 * math.pi * arp_freq * t)
        value = int(max(-1.0, min(1.0, sample * env * fade * VOLUME)) * 32767)
        frames += struct.pack("<hh", value, value)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))
    return track_record(seed)
