"""Faces and personal information (2026-12-12 rules from 공주).

- A photo with people may be used only when its source page was checked:
  licence, commercial use and the terms about people. The check is recorded
  per slide in editorial["photos"].
- When that record is missing or incomplete, only the faces are mosaicked.
- Health/safety posts, sponsored or affiliate posts and the owner's own photos
  never show a recognisable face.
- Age in months is fine as general guidance. Text that points to the owner's
  own child or home is not.
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image

MODEL = Path(__file__).with_name("models") / "face_detection_yunet_2023mar.onnx"
SCORE = 0.8
NO_FACE_CATEGORIES = {"안전건강"}

_detector = None


def need(ok, message):
    if not ok:
        raise ValueError(message)


def _cv():
    import cv2
    import numpy as np
    return cv2, np


def faces(image: Image.Image) -> list[tuple[int, int, int, int]]:
    """Return face boxes (x, y, w, h) in pixel coordinates."""
    global _detector
    cv2, np = _cv()
    if _detector is None:
        _detector = cv2.FaceDetectorYN.create(str(MODEL), "", (320, 320), SCORE, 0.3, 5000)
    rgb = image.convert("RGB")
    scale = min(1.0, 1600 / max(rgb.size))
    if scale < 1:
        rgb = rgb.resize((round(rgb.width * scale), round(rgb.height * scale)))
    bgr = np.ascontiguousarray(np.asarray(rgb)[:, :, ::-1])
    _detector.setInputSize((bgr.shape[1], bgr.shape[0]))
    _, found = _detector.detect(bgr)
    if found is None:
        return []
    return [tuple(round(float(v) / scale) for v in row[:4]) for row in found]


def mosaic(image: Image.Image, boxes, pad=0.35, blocks=8) -> Image.Image:
    """Pixelate each face box (padded) so the face can't be recognised."""
    out = image.convert("RGB").copy()
    for x, y, w, h in boxes:
        px, py = int(w * pad), int(h * pad)
        box = (max(0, x - px), max(0, y - py), min(out.width, x + w + px), min(out.height, y + h + py))
        if box[2] - box[0] < 2 or box[3] - box[1] < 2:
            continue
        part = out.crop(box)
        n = max(2, min(blocks, part.width // 4))
        small = part.resize((n, max(2, round(n * part.height / part.width))), Image.Resampling.BILINEAR)
        out.paste(small.resize(part.size, Image.Resampling.NEAREST), box[:2])
    return out


def rights_checked(record) -> bool:
    """True only when the source page check for a photo with people is complete."""
    if not isinstance(record, dict):
        return False
    u = urlsplit(str(record.get("source_url", "")))
    try:
        date.fromisoformat(str(record.get("checked", "")))
    except ValueError:
        return False
    return (u.scheme == "https" and bool(u.hostname) and bool(str(record.get("license", "")).strip())
            and record.get("commercial_use") is True and record.get("people_allowed") is True
            and record.get("own_photo") is not True)


def sponsored(plan) -> bool:
    return bool(plan.get("sponsored")) or any(
        x.get("featured") and x.get("kind") != "free" for x in plan.get("inventory", []))


def faces_allowed(plan, index) -> bool:
    """May slide `index` (1-5) show faces unmasked?"""
    photos = plan.get("photos") or []
    record = photos[index - 1] if 0 < index <= len(photos) else None
    return (plan.get("category") not in NO_FACE_CATEGORIES and not sponsored(plan)
            and rights_checked(record))


def clean_photo(path: Path, plan, index) -> int:
    """Mosaic faces in a build source photo in place unless the slide may show them."""
    if faces_allowed(plan, index):
        return 0
    with Image.open(path) as im:
        im.load()
        boxes = faces(im)
        if not boxes:
            return 0
        fixed = mosaic(im, boxes)
    fixed.save(path, "JPEG", quality=95)
    return len(boxes)


def clip_faces(path: Path, every=1.0) -> int:
    """Count frames (sampled every `every` seconds) that show a face."""
    cv2, _ = _cv()
    cap = cv2.VideoCapture(str(path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    step, n, hits = max(1, round(fps * every)), 0, 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if n % step == 0 and faces(Image.fromarray(frame[:, :, ::-1])):
            hits += 1
        n += 1
    cap.release()
    return hits


def check_cards(folder: Path, plan, names) -> None:
    """Staging gate: a finished card may show a face only where the rules allow it."""
    for index, name in enumerate(names, 1):
        with Image.open(folder / name) as im:
            found = faces(im)
        need(not found or faces_allowed(plan, index),
             f"{name}: 얼굴이 보입니다. 사진 출처의 이용 조건(상업적 이용·인물)을 확인해 "
             "editorial.photos에 기록하거나 얼굴을 모자이크하세요.")


PERSONAL = [
    (re.compile(r"(우리|울|저희|제|내)\s?(아이|애기|아기|딸|아들|첫째|둘째)\S{0,3}\s*\d+\s*(개월|살|세)"),
     "운영자 아이의 나이"),
    (re.compile(r"(우리|울|저희|제|내)\s?(아이|애기|아기|딸|아들|첫째|둘째)?\S{0,3}\s*[가-힣A-Za-z]*(어린이집|유치원|초등학교)"),
     "운영자 아이의 어린이집·학교"),
    (re.compile(r"(우리|울|저희)\s?(동네|집|아파트|단지)\s?[가-힣0-9]+(동|아파트|단지)"), "사는 곳"),
    (re.compile(r"\d+\s*동\s*\d+\s*호"), "동·호수 주소"),
    (re.compile(r"01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}"), "전화번호"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "이메일 주소"),
]


def personal_info(*texts) -> list[str]:
    """Return labels of personal details found in public text."""
    found = []
    for text in texts:
        for pattern, label in PERSONAL:
            if text and pattern.search(text) and label not in found:
                found.append(label)
    return found


def check_text(*texts) -> None:
    found = personal_info(*texts)
    need(not found, "공개 문구에 개인정보가 있습니다: " + ", ".join(found))


def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(description="Mosaic faces in images (only faces are covered).")
    p.add_argument("images", nargs="+", type=Path)
    args = p.parse_args(argv)
    for path in args.images:
        with Image.open(path) as im:
            im.load()
            boxes = faces(im)
            if boxes:
                mosaic(im, boxes).save(path, "JPEG", quality=95)
        print(f"{path}: {len(boxes)} face(s) mosaicked")


if __name__ == "__main__":
    main()
