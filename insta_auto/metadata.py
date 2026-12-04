"""EXIF / XMP / ICC / GPS 등 메타데이터 제거.

이미지는 '픽셀만 새 이미지로 복사'해서 저장하므로 원본의 모든 메타데이터 블록이 사라진다.
ICC 프로파일이 붙은 사진(예: 아이폰 Display P3)은 색이 틀어지지 않도록 먼저 sRGB로 변환한 뒤 ICC를 버린다.
(인스타·스레드 공식 문서 모두 sRGB 이미지를 요구한다.)
"""
from __future__ import annotations

import io
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageCms, ImageOps


def _to_srgb(img: Image.Image) -> Image.Image:
    icc = img.info.get("icc_profile")
    if not icc:
        return img.convert("RGB")
    try:
        src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        dst = ImageCms.createProfile("sRGB")
        rgb = img.convert("RGB")
        return ImageCms.profileToProfile(rgb, src, dst, outputMode="RGB")
    except Exception:
        return img.convert("RGB")


def clean_image(img: Image.Image) -> Image.Image:
    """메타데이터 없는 새 RGB 이미지 반환 (EXIF 회전값은 픽셀에 반영 후 제거)."""
    img = ImageOps.exif_transpose(img)
    img = _to_srgb(img)
    fresh = Image.new("RGB", img.size)
    fresh.paste(img)
    return fresh  # fresh.info 는 비어 있음


def strip_image(src: str | Path, dst: str | Path, quality: int = 92) -> Path:
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src) as im:
        out = clean_image(im)
    save_clean_jpeg(out, dst, quality)
    return dst


def save_clean_jpeg(img: Image.Image, dst: str | Path, quality: int = 92) -> Path:
    """메타데이터 없이 JPEG 저장 (인스타 이미지 게시는 JPEG만 지원)."""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    img = img.convert("RGB")
    img.save(dst, "JPEG", quality=quality, optimize=True, exif=b"", icc_profile=None)
    return dst


def strip_video(src: str | Path, dst: str | Path) -> Path:
    """ffmpeg로 컨테이너/스트림 메타데이터(촬영일, GPS, 기기명 등) 제거. 재인코딩 없이 복사."""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error", "-i", str(src),
        "-map", "0", "-map_metadata", "-1", "-map_chapters", "-1",
        "-metadata", "creation_time=", "-c", "copy", "-movflags", "+faststart", str(dst),
    ]
    subprocess.run(cmd, check=True)
    return dst


def image_metadata_report(path: str | Path) -> dict:
    """남아있는 메타데이터를 점검 (검수용). 비어 있으면 깨끗한 것."""
    found: dict = {}
    with Image.open(path) as im:
        if im.getexif():
            found["exif"] = len(im.getexif())
        for key in ("icc_profile", "xmp", "XML:com.adobe.xmp", "exif", "photoshop", "comment"):
            if im.info.get(key):
                found[key] = True
    raw = Path(path).read_bytes()
    if b"http://ns.adobe.com/xap/1.0/" in raw or b"<x:xmpmeta" in raw:
        found["xmp_bytes"] = True
    if b"Exif\x00\x00" in raw:
        found["exif_bytes"] = True
    if b"ICC_PROFILE" in raw:
        found["icc_bytes"] = True
    return found


def video_metadata_report(path: str | Path) -> dict:
    """ffprobe로 남은 태그 점검. 인코더 이름(encoder)과 기본 handler_name은 개인정보가 아니므로 제외."""
    if not shutil.which("ffprobe"):
        return {"error": "ffprobe 없음"}
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format_tags:stream_tags", "-of", "default=nw=1", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout
    ignore = ("encoder", "handler_name", "vendor_id", "major_brand", "minor_version", "compatible_brands", "language")
    tags = {}
    for line in out.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            k = k.replace("TAG:", "")
            if k not in ignore and v:
                tags[k] = v
    return tags
