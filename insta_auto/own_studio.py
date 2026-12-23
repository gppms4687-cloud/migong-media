"""Make a reel, carousel cards and a Threads photo from the owner's own footage.

Works on local files only. Original clips stay in the private Drive folder;
only the finished, silent-source, metadata-free files leave this step.

SPEC.json for a reel:
  {"pillar": "home", "question": "...", "cta": "...",
   "scenes": [{"file": "a.mp4", "start": 1.0, "seconds": 3, "text": "..."}, ...],
   "threads": {"file": "a.mp4", "at": 2.0}}
SPEC.json for a carousel has "cards" (five) instead of "scenes":
  {"visual": "photo", "file": "b.jpg", "heading": "...", "rows": [["label", "value"]]}
  {"visual": "graphic", "heading": "...", "rows": [["label", "value"]]}
"""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw, ImageOps, UnidentifiedImageError

from .editorial import need
from .metadata import clean_image, save_clean_jpeg
from .music import write_music_bed
from .ownmedia import CARD_SIZE, CARDS, REEL_SECONDS, THREAD_IMAGE
from .studio import GREY, INK, PANEL, WHITE, rounded, tint, words

COLORS = {"home": "#ee8a2f", "outing": "#5c73e6"}
FPS = 30
NAME = "@migongmom_on_the_road"
VIDEO = {".mp4", ".mov", ".m4v"}
HDR = {"arib-std-b67", "smpte2084"}
TO_SDR = ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
          "zscale=t=bt709:m=bt709:r=tv,")
ACCOUNT_BOX = (64, 1262, 504, 1302)
# Instagram draws its own buttons and text outside x 0-850, y 230-1440 of a reel.
# The right edge keeps 10 px spare because video compression smears bright box edges.
SAFE = (64, 230, 840, 1440)


def _source(folder: Path, name: str) -> Path:
    need(isinstance(name, str) and name and Path(name).name == name and "\\" not in name, f"파일 이름만 적으세요: {name}")
    need((folder / name).is_file(), f"촬영본이 없습니다: {name}")
    return folder / name


def _ffmpeg(*args) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *map(str, args)], check=True)


def _probe(path: Path) -> tuple[float, bool]:
    data = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
        "stream=color_transfer:format=duration", "-of", "json", str(path)]))
    need(data.get("streams"), f"영상을 열 수 없습니다: {path.name}")
    return float(data["format"]["duration"]), data["streams"][0].get("color_transfer") in HDR


def _need_length(path: Path, until: float) -> bool:
    """A clip is never frozen or looped to fill a scene. Returns whether it is HDR."""
    length, hdr = _probe(path)
    need(until <= length + .05, f"촬영본이 짧습니다: {path.name}은 {length:.1f}초인데 {until:.1f}초까지 필요합니다")
    return hdr


def _picture(path: Path, at: float = 0.0) -> Image.Image:
    """An upright photo, or one frame of a clip."""
    if path.suffix.lower() in VIDEO:
        hdr = _need_length(path, at + 1 / FPS)
        with TemporaryDirectory() as tmp:
            still = Path(tmp) / "still.png"
            _ffmpeg("-ss", at, "-i", path, "-frames:v", 1, "-vf", (TO_SDR if hdr else "") + "format=rgb24", still)
            with Image.open(still) as im:
                return im.convert("RGB")
    try:
        with Image.open(path) as im:
            return clean_image(im)  # upright, sRGB and without comments or location
    except UnidentifiedImageError:
        raise ValueError(f"사진을 열 수 없습니다. JPG로 바꿔 주세요: {path.name}") from None


def _box(d, y, h, text, fill, color, outline=None):
    """A caption of at most two lines inside the safe area."""
    left, _, right, _ = SAFE
    d.rounded_rectangle((left, y, right - 1, y + h), 32, fill, outline=outline, width=6)
    words(d, (left + 36, y + 20, right - left - 72, h - 40), text, 60, 44, lines=2, color=color)


def _layer(accent, text, question=None, cta=None) -> Image.Image:
    layer = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    if question:
        _box(d, SAFE[1], 200, question, WHITE, INK, outline=accent)
    if cta:
        _box(d, SAFE[1], 200, cta, INK, WHITE)
    if text:
        _box(d, 1170, 200, text, PANEL, INK)
    d.rounded_rectangle((SAFE[0], 1390, SAFE[0] + 420, 1438), 24, PANEL)
    words(d, (SAFE[0] + 24, 1394, 372, 40), NAME, 26, 22, color=GREY)
    return layer


def reel(spec: dict, source: Path, target: Path) -> dict:
    """Render silent footage with captions and the existing free music. Returns the music record."""
    scenes = spec.get("scenes") or []
    accent = COLORS[spec["pillar"]]
    need(len(scenes) >= 2, "릴스는 두 장면 이상이어야 질문과 마지막 요청이 겹치지 않습니다")
    total = sum(float(s["seconds"]) for s in scenes)
    lo, hi = REEL_SECONDS
    need(lo <= total <= hi, f"릴스는 {lo}~{hi}초 (지금 {total:.1f}초)")
    clips = [_source(source, s["file"]) for s in scenes]
    hdr = [_need_length(c, float(s.get("start", 0)) + float(s["seconds"])) for c, s in zip(clips, scenes)]
    last = len(scenes) - 1
    layers = [_layer(accent, s.get("text"), spec["question"] if i == 0 else None, spec["cta"] if i == last else None)
              for i, s in enumerate(scenes)]
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        frames = 0
        for i, (clip, scene) in enumerate(zip(clips, scenes)):
            layers[i].save(root / f"{i}.png")
            count = round(float(scene["seconds"]) * FPS)
            frames += count
            # ffmpeg turns the picture upright from the phone's rotation flag before the filters run.
            graph = (f"[0:v]{TO_SDR if hdr[i] else ''}scale=1080:1920:force_original_aspect_ratio=increase,"
                     f"crop=1080:1920,setsar=1,fps={FPS}[bg];[bg][1:v]overlay=0:0:format=auto,format=yuv420p")
            _ffmpeg("-ss", scene.get("start", 0), "-i", clip, "-i", root / f"{i}.png", "-filter_complex", graph,
                    "-an", "-frames:v", count, "-c:v", "libx264", "-preset", "veryfast", "-crf", 20,
                    "-map_metadata", -1, root / f"{i}.mp4")
        (root / "list").write_text("".join(f"file '{i}.mp4'\n" for i in range(len(scenes))))
        info = write_music_bed(root / "music.wav", frames / FPS, seed=spec["question"])
        _ffmpeg("-f", "concat", "-safe", 1, "-i", root / "list", "-i", root / "music.wav", "-map", "0:v", "-map", "1:a",
                "-c:v", "copy", "-c:a", "aac", "-ar", 48000, "-b:a", "128k", "-map_metadata", -1,
                "-movflags", "+faststart", root / "reel.mp4")
        made = float(subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                              "stream=duration", "-of", "default=nw=1:nk=1", str(root / "reel.mp4")]))
        need(abs(made - total) <= .1, f"만든 영상 길이가 다릅니다: {made:.1f}초")
        target.write_bytes((root / "reel.mp4").read_bytes())
    return info


def card(spec: dict, source: Path, index: int) -> Image.Image:
    """Card `index` (1-5). A photo card keeps the photo area that the duplicate check compares."""
    item = spec["cards"][index - 1]
    accent = COLORS[spec["pillar"]]
    im = Image.new("RGB", CARD_SIZE, accent)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((36, 36, 1043, 1313), 44, PANEL)
    d.rounded_rectangle((900, 62, 1016, 110), 24, accent)
    words(d, (900, 62, 116, 48), f"{index}/5", 28, 22, color=WHITE, anchor="c")
    if index > 1:
        words(d, (64, 60, 800, 52), spec["question"], 32, 24, color=accent)
    rows = item.get("rows") or []
    need(all(isinstance(r, list) and len(r) == 2 for r in rows), "rows는 [이름, 내용] 목록")
    if item["visual"] == "photo":
        need(len(rows) <= 3, "사진 카드의 정보는 3줄까지")
        height = 664 if rows else 884
        photo = ImageOps.fit(_picture(_source(source, item["file"]), float(item.get("at", 0))), (952, height),
                             Image.Resampling.LANCZOS)
        im.paste(photo, (64, 128), rounded(im, (952, height), 32))
        words(d, (64, 128 + height + 14, 952, 150 if not rows else 104), item["heading"], 60, 42, lines=2)
        for i, (label, value) in enumerate(rows):
            y = 926 + i * 96
            d.ellipse((66, y + 30, 80, y + 44), accent)
            words(d, (98, y, 220, 76), label, 36, 26, color=accent)
            words(d, (330, y, 686, 76), value, 38, 28, bold=False)
    else:
        need(2 <= len(rows) <= 5, "글자 카드의 정보는 2~5줄")
        words(d, (64, 150, 952, 180), item["heading"], 72, 48, lines=2)
        step = 860 // len(rows)
        for i, (label, value) in enumerate(rows):
            y = 360 + i * step
            d.rounded_rectangle((64, y, 1016, y + step - 24), 28, tint(accent, .14))
            middle = y + (step - 24) // 2
            words(d, (100, middle - 60, 230, 120), label, 44, 30, lines=2, color=accent)
            words(d, (350, middle - 60, 630, 120), value, 44, 30, lines=2, bold=False)
    x0, y0, x1, y1 = ACCOUNT_BOX
    words(d, (x0, y0, x1 - x0, y1 - y0), NAME, 26, 22, color=GREY)
    if index == 5 and spec.get("cta"):
        words(d, (516, 1262, 500, 40), spec["cta"], 28, 22, color=accent, anchor="rm")
    return im


def threads_image(source: Path, target: Path, at: float = 0.0) -> None:
    save_clean_jpeg(ImageOps.fit(_picture(source, at), CARD_SIZE, Image.Resampling.LANCZOS), target)


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="촬영본으로 릴스 또는 카드를 만듭니다. 게시하지 않습니다.")
    p.add_argument("spec", type=Path)
    p.add_argument("--source", type=Path, required=True, help="드라이브에서 내려받은 촬영본 폴더 (저장소 밖)")
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args(argv)
    spec = json.loads(a.spec.read_text(encoding="utf-8"))
    need(bool(spec.get("scenes")) != bool(spec.get("cards")), "scenes(릴스)와 cards(캐러셀) 중 하나만 적으세요")
    a.out.mkdir(parents=True, exist_ok=True)
    if spec.get("scenes"):
        info = reel(spec, a.source, a.out / "reel.mp4")
        (a.out / "reel.music.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        need(len(spec["cards"]) == 5, "카드 5장 필요")
        for i, name in enumerate(CARDS, 1):
            save_clean_jpeg(card(spec, a.source, i), a.out / name)
    thread = spec["threads"]
    threads_image(_source(a.source, thread["file"]), a.out / THREAD_IMAGE, float(thread.get("at", 0)))
    print(f"만들었습니다: {', '.join(sorted(x.name for x in a.out.iterdir()))}")


if __name__ == "__main__":
    main()
