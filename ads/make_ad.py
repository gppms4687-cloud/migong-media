"""광고형 릴스(9:16, 45~60초)와 1080x1080 피드 한 장을 ad.json 하나로 만든다.

사용:  python ads/make_ad.py ads/<편 폴더>
입력:  <편 폴더>/ad.json, <편 폴더>/scenes/S1.mp4 … (힉스필드 생성 컷, 없으면 임시 화면)
출력:  <편 폴더>/out/reel.mp4, feed.jpg, cover.jpg, frames/*.jpg (검수용 컷별 정지화면)

규칙 (광고형에만 적용, ads/README.md 참고)
- 장면 컷(scene): 힉스필드 생활 장면 + 왼쪽 위 'AI 연출 장면' 라벨 + 굵은 자막과 반투명 크림 바
- 정보 컷(card/cta): 판매 페이지·공식 자료 문구로 만든 자체 카드. 한글·숫자는 전부 여기서 후편집.
- 글자는 위 220px, 아래 380px, 좌우 72px 안전 여백 안쪽에만 (릴스 UI 가림 방지)
- 메타데이터 제거: JPEG는 EXIF 없이 저장, MP4는 -map_metadata -1
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
FONT_DIR = HERE / "fonts"
RW, RH = 1080, 1920
TOP, BOTTOM, SIDE = 220, 380, 72
CREAM = (255, 248, 231)
INK = (51, 45, 40)
SUB = (120, 106, 94)
CLAY = (214, 122, 92)
FPS = 30


def F(size: int, weight: int = 700) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_DIR / f"NotoSansKR-{weight}.ttf"), size)


def tw(d, s, f):
    l, _, r, _ = d.textbbox((0, 0), s, font=f)
    return r - l


def wrap(d, text, f, max_w):
    out = []
    for para in text.split("\n"):
        cur = ""
        for word in para.split(" "):
            cand = (cur + " " + word).strip()
            if tw(d, cand, f) <= max_w:
                cur = cand
                continue
            if cur:
                out.append(cur)
            cur = word
            while tw(d, cur, f) > max_w:  # 한 단어가 너무 길면 글자 단위
                i = len(cur)
                while i > 1 and tw(d, cur[:i], f) > max_w:
                    i -= 1
                out.append(cur[:i])
                cur = cur[i:]
        out.append(cur)
    return out


def draw_lines(d, lines, f, x, y, lh, fill, center_w=None):
    for ln in lines:
        xx = x + (center_w - tw(d, ln, f)) // 2 if center_w else x
        d.text((xx, y), ln, font=f, fill=fill)
        y += lh
    return y


def fit(d, text, max_w, max_h, start, minimum, weight=700, sp=1.28):
    s = start
    while s >= minimum:
        f = F(s, weight)
        ls = wrap(d, text, f, max_w)
        if len(ls) * int(s * sp) <= max_h:
            return ls, f, int(s * sp)
        s -= 2
    f = F(minimum, weight)
    return wrap(d, text, f, max_w), f, int(minimum * sp)


def rrect(img, box, fill, r=36, outline=None, width=0):
    ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(ov).rounded_rectangle(box, radius=r, fill=fill, outline=outline, width=width)
    return Image.alpha_composite(img.convert("RGBA"), ov)


PHOTOS: dict = {}   # key -> (Path, credit)


def photo_fill(key: str, size, focus_y=0.5) -> Image.Image:
    from PIL import ImageOps
    path, _ = PHOTOS[key]
    return ImageOps.fit(Image.open(path).convert("RGB"), size, Image.LANCZOS, centering=(0.5, focus_y))


def credit_of(key: str) -> str:
    return PHOTOS[key][1]


def photo_credit_strip(img, key, y_bottom):
    """사진 아래쪽에 작은 출처 띠 (사진작가·라이선스)."""
    d = ImageDraw.Draw(img)
    f = F(24, 500)
    txt = f"사진: {credit_of(key)}"
    w = tw(d, txt, f) + 28
    img = rrect(img, (RW - SIDE - w, y_bottom - 46, RW - SIDE, y_bottom - 8), (0, 0, 0, 140), 16)
    ImageDraw.Draw(img).text((RW - SIDE - w + 14, y_bottom - 44), txt, font=f, fill=(255, 255, 255))
    return img


# ── 정보 카드 (9:16) ───────────────────────────────────────────
def card(seg: dict, product_line: str) -> Image.Image:
    img = Image.new("RGBA", (RW, RH), (*CREAM, 255))
    PH = 860  # 위쪽 사진 영역(그림 위주): 화면의 약 절반
    if seg.get("photo"):
        img.paste(photo_fill(seg["photo"], (RW, PH), seg.get("photo_focus_y", 0.5)), (0, 0))
        img = photo_credit_strip(img, seg["photo"], PH)
    d = ImageDraw.Draw(img)
    x0, x1 = SIDE, RW - SIDE
    w = x1 - x0
    # 번호 + 항목 알약 (사진 위, 위쪽 안전 여백 안)
    lab = f"{seg['num']} · {seg['label']}"
    lf = F(50, 900)
    img = rrect(img, (x0, TOP - 40, x0 + tw(d, lab, lf) + 56, TOP + 44), (*CLAY, 240), 40)
    d = ImageDraw.Draw(img)
    d.text((x0 + 28, TOP - 36), lab, font=lf, fill=(255, 255, 255))
    y = PH + 34
    ls, f, lh = fit(d, seg["big"], w, 230, 104, 60, 900, 1.15)
    y = draw_lines(d, ls, f, x0, y, lh, INK) + 22
    # 판매 페이지 표기 '확대' 상자
    d2 = ImageDraw.Draw(img)
    ql, qf, qlh = fit(d2, seg["quote"], w - 80, 170, 42, 28, 700, 1.32)
    box_h = 84 + len(ql) * qlh + 26
    img = rrect(img, (x0, y, x1, y + box_h), (255, 255, 255, 255), 30, outline=(*INK, 255), width=5)
    d = ImageDraw.Draw(img)
    tag = "상품 페이지 표기 확대"
    tf = F(30, 700)
    img = rrect(img, (x0 + 28, y + 24, x0 + 28 + tw(d, tag, tf) + 36, y + 72), (*INK, 255), 22)
    d = ImageDraw.Draw(img)
    d.text((x0 + 46, y + 28), tag, font=tf, fill=CREAM)
    draw_lines(d, ql, qf, x0 + 40, y + 84, qlh, INK)
    y += box_h + 20
    if seg.get("note"):
        nl, nf, nlh = fit(d, seg["note"], w, 60, 38, 28, 500)
        y = draw_lines(d, nl, nf, x0, y, nlh, SUB) + 6
    # 출처 (아래 안전 여백 위)
    sf = F(26, 500)
    src = wrap(d, product_line, sf, w)[:2]
    yb = max(y + 18, RH - BOTTOM - len(src) * 36)  # 내용과 겹치지 않게
    draw_lines(d, src, sf, x0, yb, 36, SUB)
    assert yb + len(src) * 36 <= RH - 200, f"{seg['id']}: 글이 아래 안전 여백을 넘음"
    return img.convert("RGB")


def cta(seg: dict, footer: str) -> Image.Image:
    img = Image.new("RGBA", (RW, RH), (*CREAM, 255))
    PH = 560
    if seg.get("photo"):
        img.paste(photo_fill(seg["photo"], (RW, PH), seg.get("photo_focus_y", 0.5)), (0, 0))
        img = photo_credit_strip(img, seg["photo"], PH)
    d = ImageDraw.Draw(img)
    x0, x1 = SIDE, RW - SIDE
    w = x1 - x0
    y = PH + 30
    ls, f, lh = fit(d, seg["title"], w, 110, 76, 50, 900, 1.2)
    y = draw_lines(d, ls, f, x0, y, lh, INK) + 36
    bf = F(46, 700)
    for i, b in enumerate(seg["bullets"], 1):
        img = rrect(img, (x0, y, x1, y + 84), (255, 255, 255, 255), 24)
        d = ImageDraw.Draw(img)
        d.text((x0 + 30, y + 12), f"{i:02d} ·", font=F(44, 900), fill=CLAY)
        bl, bff, _ = fit(d, b, w - 170, 62, 44, 30, 700)
        d.text((x0 + 140, y + 12), bl[0], font=bff, fill=INK)
        y += 96
    y += 8
    img = rrect(img, (x0, y, x1, y + 110), (*INK, 255), 30)
    d = ImageDraw.Draw(img)
    al, af, alh = fit(d, seg["action_line"], w - 60, 90, 46, 32, 900)
    draw_lines(d, al, af, x0, y + (110 - len(al) * alh) // 2 - 4, alh, CREAM, center_w=w)
    sf = F(28, 500)
    src = wrap(d, footer, sf, w)[:3]
    draw_lines(d, src, sf, x0, RH - BOTTOM - len(src) * 40, 40, SUB)
    return img.convert("RGB")


# ── 장면 컷 위에 얹는 투명 오버레이 (AI 라벨 + 자막 바) ────────────
def scene_overlay(seg: dict, ai: bool = True) -> Image.Image:
    img = Image.new("RGBA", (RW, RH), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if ai:
        lab = "AI 연출 장면"
        lf = F(32, 700)
        img = rrect(img, (SIDE, TOP - 90, SIDE + tw(d, lab, lf) + 44, TOP - 34), (0, 0, 0, 150), 28)
        d = ImageDraw.Draw(img)
        d.text((SIDE + 22, TOP - 88), lab, font=lf, fill=(255, 255, 255))
    w = RW - 2 * SIDE
    ls, f, lh = fit(d, seg["subtitle"], w - 60, 260, 66, 44, 900, 1.25)
    bar_h = len(ls) * lh + 70
    yb = RH - BOTTOM - 40
    img = rrect(img, (SIDE, yb - bar_h, RW - SIDE, yb), (*CREAM, 215), 30)
    d = ImageDraw.Draw(img)
    draw_lines(d, ls, f, SIDE + 30, yb - bar_h + 30, lh, INK, center_w=w - 60)
    return img


def placeholder(seg: dict) -> Image.Image:
    """힉스필드 컷이 아직 없을 때의 임시 화면 (미리보기 전용)."""
    img = Image.new("RGB", (RW, RH), (92, 84, 76))
    d = ImageDraw.Draw(img)
    x0, w = SIDE, RW - 2 * SIDE
    y = TOP + 40
    d.text((x0, y), f"힉스필드 컷 {seg['id']} 자리 ({seg['end'] - seg['start']:.1f}초)", font=F(44, 900), fill=CREAM)
    y += 90
    for k, lab in (("action", "동작"), ("camera", "카메라"), ("light", "조명")):
        ls, f, lh = fit(d, f"{lab}: {seg[k]}", w, 200, 36, 28, 500)
        y = draw_lines(d, ls, f, x0, y, lh, (235, 225, 210)) + 18
    return img


def save_jpg(img: Image.Image, path: Path, q=92):
    clean = Image.new("RGB", img.size)
    clean.paste(img.convert("RGB"))
    clean.save(path, "JPEG", quality=q, optimize=True)  # EXIF/ICC 없이 저장


def run(cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def seg_video(seg, still: Path | None, clip: Path | None, overlay: Path | None, out: Path):
    dur = round(seg["end"] - seg["start"], 3)
    venc = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(FPS), "-preset", "medium", "-crf", "20"]
    if clip:
        vf = (f"[0:v]scale={RW}:{RH}:force_original_aspect_ratio=increase,crop={RW}:{RH},setsar=1,fps={FPS}[b];"
              f"[b][1:v]overlay=0:0[v]")
        run(["ffmpeg", "-y", "-i", str(clip), "-loop", "1", "-i", str(overlay), "-t", str(dur),
             "-filter_complex", vf, "-map", "[v]", "-an", *venc, str(out)])
    else:
        # 정지 카드는 아주 느린 확대(1.00→1.03)로 '확대해 보여주기' 느낌만
        frames = int(dur * FPS)
        vf = (f"scale={RW*2}:{RH*2},zoompan=z='1+0.03*on/{frames}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
              f":d={frames}:s={RW}x{RH}:fps={FPS}")
        if overlay:
            run(["ffmpeg", "-y", "-loop", "1", "-i", str(still), "-loop", "1", "-i", str(overlay), "-t", str(dur),
                 "-filter_complex", f"[0:v]{vf}[b];[b][1:v]overlay=0:0[v]", "-map", "[v]", *venc, str(out)])
        else:
            run(["ffmpeg", "-y", "-loop", "1", "-i", str(still), "-t", str(dur), "-vf", vf, *venc, str(out)])


def build(ep: Path):
    ad = json.loads((ep / "ad.json").read_text(encoding="utf-8"))
    pj = ep / "photos.json"
    if pj.exists():
        for k, p in json.loads(pj.read_text(encoding="utf-8"))["photos"].items():
            f = ep / "photos" / f"{k}.jpg"
            if not f.exists():
                sys.exit(f"사진 없음: {f} → python ads/fetch_photos.py {ep} 먼저 실행")
            PHOTOS[k] = (f, f"{p['author']} · {p['license']} · 위키미디어 공용")
    for s in ad["segments"]:
        if s.get("photo") and s["photo"] not in PHOTOS:
            sys.exit(f"{s['id']}: photos.json 에 '{s['photo']}' 없음")
    out = ep / "out"
    frames = out / "frames"
    frames.mkdir(parents=True, exist_ok=True)
    prod = ad["product"]
    src_line = f"정보: {prod['seller']} 상품 페이지 표기 · {ad['facts_checked']} 확인 · {prod['disclosure']} · 사진은 참고용(실제 상품 아님)"
    segs = ad["segments"]
    total = segs[-1]["end"] - segs[0]["start"]
    assert 45 <= total <= 60, f"길이 {total}초: 광고형 릴스는 45~60초"
    for a, b in zip(segs, segs[1:]):
        assert abs(a["end"] - b["start"]) < 1e-6, f"{a['id']}→{b['id']} 시간이 이어지지 않음"
    tmp = Path(tempfile.mkdtemp())
    parts, missing = [], []
    for s in segs:
        part = tmp / f"{s['id']}.mp4"
        if s["kind"] == "scene":
            ov = tmp / f"{s['id']}_ov.png"
            scene_overlay(s).save(ov)
            clip = ep / "scenes" / f"{s['id']}.mp4"
            if clip.exists():  # 힉스필드 등 AI 생성 컷 → AI 라벨 포함 오버레이
                seg_video(s, None, clip, ov, part)
                run(["ffmpeg", "-y", "-ss", "1", "-i", str(part), "-frames:v", "1", str(frames / f"{s['id']}.jpg")])
            elif s.get("photo"):  # 실제 사진 → AI 라벨 없이 자막만
                ov_real = tmp / f"{s['id']}_ovr.png"
                o = scene_overlay(s, ai=False)
                o = photo_credit_strip(o, s["photo"], TOP - 40)
                o.save(ov_real)
                still = tmp / f"{s['id']}.png"
                photo_fill(s["photo"], (RW, RH), s.get("photo_focus_y", 0.5)).save(still)
                seg_video(s, still, None, ov_real, part)
                base = Image.open(still).convert("RGBA")
                save_jpg(Image.alpha_composite(base, Image.open(ov_real)), frames / f"{s['id']}.jpg")
            else:
                missing.append(s["id"])
                still = tmp / f"{s['id']}.png"
                placeholder(s).save(still)
                seg_video(s, still, None, ov, part)
                base = placeholder(s).convert("RGBA")
                save_jpg(Image.alpha_composite(base, Image.open(ov)), frames / f"{s['id']}.jpg")
        else:
            img = card(s, src_line) if s["kind"] == "card" else cta(s, ad["feed"]["footer"])
            still = tmp / f"{s['id']}.png"
            img.save(still)
            save_jpg(img, frames / f"{s['id']}.jpg")
            seg_video(s, still, None, None, part)
        parts.append(part)
    lst = tmp / "list.txt"
    lst.write_text("".join(f"file '{p}'\n" for p in parts))
    reel = out / "reel.mp4"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
         "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
         "-map", "0:v", "-map", "1:a", "-shortest", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
         "-map_metadata", "-1", "-movflags", "+faststart", str(reel)])
    shutil.copy(frames / f"{segs[0]['id']}.jpg", out / "cover.jpg")
    save_jpg(feed(ad["feed"]), out / "feed.jpg")
    for old in frames.glob("*.jpg"):  # 없어진 컷의 옛 프레임 정리
        if old.stem not in {x["id"] for x in segs}:
            old.unlink()
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"✅ {reel} ({total:.1f}초)  feed.jpg  frames/{len(segs)}장")
    if missing:
        print(f"⚠️ 힉스필드 컷 없음 → 임시 화면 사용: {', '.join(missing)} (scenes/<ID>.mp4 로 넣고 다시 실행)")


# ── 1080x1080 피드 한 장 ──────────────────────────────────────
def feed(fd: dict) -> Image.Image:
    S, M = 1080, 48
    img = Image.new("RGBA", (S, S), (*CREAM, 255))
    PH = 0
    if fd.get("photo"):
        PH = 440
        img.paste(photo_fill(fd["photo"], (S, PH), fd.get("photo_focus_y", 0.5)), (0, 0))
        d = ImageDraw.Draw(img)
        f0 = F(20, 500)
        t0 = f"사진: {credit_of(fd['photo'])}"
        img = rrect(img, (S - M - tw(d, t0, f0) - 24, PH - 40, S - M, PH - 8), (0, 0, 0, 140), 14)
        ImageDraw.Draw(img).text((S - M - tw(d, t0, f0) - 12, PH - 38), t0, font=f0, fill=(255, 255, 255))
        # 제목은 사진 위 반투명 크림 띠
        d = ImageDraw.Draw(img)
        ls, f, lh = fit(d, fd["title"].replace("\n", " "), S - 2 * M - 48, 70, 56, 40, 900, 1.15)
        img = rrect(img, (M, M, M + tw(d, ls[0], f) + 48, M + lh + 30), (*CREAM, 235), 26)
        d = ImageDraw.Draw(img)
        d.text((M + 24, M + 10), ls[0], font=f, fill=INK)
    d = ImageDraw.Draw(img)
    w = S - 2 * M
    y = PH + 16
    if not PH:
        ls, f, lh = fit(d, fd["title"], w, 200, 78, 52, 900, 1.18)
        y = draw_lines(d, ls, f, M, M, lh, INK) + 22
    row_h = 92
    for i, (k, v) in enumerate(fd["rows"], 1):
        img = rrect(img, (M, y, S - M, y + row_h - 12), (255, 255, 255, 255), 22)
        d = ImageDraw.Draw(img)
        d.text((M + 24, y + 10), f"{i:02d}", font=F(46, 900), fill=CLAY)
        d.text((M + 104, y + 12), k, font=F(40, 900), fill=INK)
        kv = 104 + 28 + max(tw(d, r[0], F(40, 900)) for r in fd["rows"])
        vl, vf, _ = fit(d, v, w - kv - 24, 56, 40, 26, 700)
        d.text((M + kv, y + 14), vl[0], font=vf, fill=INK)
        y += row_h
    img = rrect(img, (M, y, S - M, y + 72), (*INK, 255), 24)
    d = ImageDraw.Draw(img)
    al, af, alh = fit(d, fd["action_line"], w - 40, 60, 38, 26, 900)
    draw_lines(d, al, af, M, y + 10, alh, CREAM, center_w=w)
    sf = F(20, 500)
    fl = wrap(d, fd["footer"], sf, w)[:2]
    draw_lines(d, fl, sf, M, S - 14 - len(fl) * 26, 26, SUB)
    return img.convert("RGB")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("사용: python ads/make_ad.py ads/<편 폴더>")
    build(Path(sys.argv[1]).resolve())
