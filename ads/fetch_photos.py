"""photos.json 의 실제 사진을 내려받아 <편>/photos/<키>.jpg 로 저장 (긴 변 1600px, EXIF·XMP·ICC 제거).

사용: python ads/fetch_photos.py ads/<편 폴더>
이미 있는 파일은 건너뛴다. 저장소에 올라가는 건 메타데이터를 지운 사본뿐이다.
"""
import io
import json
import sys
import urllib.request
from pathlib import Path

from PIL import Image, ImageOps

UA = "migong-media-ads/1.0 (https://github.com/gppms4687-cloud/migong-media)"


def main(ep: Path):
    spec = json.loads((ep / "photos.json").read_text(encoding="utf-8"))["photos"]
    out = ep / "photos"
    out.mkdir(exist_ok=True)
    for key, p in spec.items():
        dst = out / f"{key}.jpg"
        if dst.exists():
            continue
        req = urllib.request.Request(p["url"], headers={"User-Agent": UA})
        raw = urllib.request.urlopen(req, timeout=60).read()
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
        img.thumbnail((1600, 1600), Image.LANCZOS)
        clean = Image.new("RGB", img.size)
        clean.paste(img)
        clean.save(dst, "JPEG", quality=88, optimize=True)
        print(f"{dst.name} {clean.size} · {p['license']} · {p['author']}")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
