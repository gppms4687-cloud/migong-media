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


API = "https://commons.wikimedia.org/w/api.php"


def license_ok(lic: str) -> bool:
    l = lic.strip().lower()
    if "sa" in l.replace("-", " ").split() or "share" in l or "nc" in l.split() or "nd" in l.split():
        return False
    return l in ("cc0", "public domain") or l.startswith("pd") or l.startswith("cc by ") or l.startswith("cc-by-")


def plain(html: str) -> str:
    import re
    return re.sub(r"<[^>]+>", "", html or "").strip()[:60]


def search(p: dict) -> dict:
    qs = p["search"] if isinstance(p["search"], list) else [p["search"]]
    for one in qs:
        r = search_one({**p, "search": one})
        if r:
            return r
    raise SystemExit(f"조건 맞는 사진 없음: {qs}")


def search_one(p: dict):
    """photos.json 항목에 url 대신 search 가 있으면 위키미디어 공용에서 찾아
    CC0·퍼블릭 도메인·CC BY(SA·NC·ND 제외), 가로 1000px 이상 첫 결과를 고른다. exclude 제목은 건너뜀."""
    import urllib.parse
    q = urllib.parse.urlencode({
        "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
        "gsrsearch": p["search"] + " filetype:bitmap", "gsrlimit": 30,
        "prop": "imageinfo", "iiprop": "url|extmetadata|size", "iiurlwidth": 1600})
    req = urllib.request.Request(f"{API}?{q}", headers={"User-Agent": UA})
    pages = json.loads(urllib.request.urlopen(req, timeout=60).read()).get("query", {}).get("pages", {}).values()
    skip = set(p.get("exclude", []))
    for pg in sorted(pages, key=lambda x: x.get("index", 99)):
        if pg["title"] in skip:
            continue
        ii = pg["imageinfo"][0]
        md = ii.get("extmetadata", {})
        lic = md.get("LicenseShortName", {}).get("value", "")
        if not license_ok(lic) or ii["width"] < 1000 or ii["height"] < 700:
            continue
        author = plain(md.get("Artist", {}).get("value", "")) or "작가 미상"
        return {"url": ii.get("thumburl") or ii["url"], "page": ii["descriptionurl"], "title": pg["title"],
                "author": author, "license": "퍼블릭 도메인" if lic.lower().startswith(("pd", "public")) else lic}
    return None


def main(ep: Path):
    pj = ep / "photos.json"
    doc = json.loads(pj.read_text(encoding="utf-8"))
    spec = doc["photos"]
    changed = False
    for key, p in spec.items():
        if not p.get("url") and p.get("search"):
            p.update(search(p))
            changed = True
            print(f"검색 {p['search']} → {p['title']} ({p['license']})")
    if changed:
        pj.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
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
