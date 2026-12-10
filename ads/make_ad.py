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


# ── 디자인 v2: 사진을 화면 전체에 깔고, 아래쪽 그라데이션 위에 글 ──────────
PEACH = (255, 196, 160)
WHITE = (255, 255, 255)


def shade(img: Image.Image, start: float, strength: int = 235) -> Image.Image:
    """아래쪽으로 갈수록 진해지는 따뜻한 검정 그라데이션 (글 가독성)."""
    w, h = img.size
    grad = Image.linear_gradient("L").resize((w, h))
    y0 = int(h * start)
    mask = Image.new("L", (w, h), 0)
    part = grad.resize((w, h - y0)).point(lambda v: int(min(255, v * 1.25) * strength / 255))
    mask.paste(part, (0, y0))
    dark = Image.new("RGBA", (w, h), (28, 22, 18, 255))
    return Image.composite(dark, img.convert("RGBA"), mask)


def top_shade(img: Image.Image, h: int = 300, strength: int = 150) -> Image.Image:
    w, H_ = img.size
    grad = Image.linear_gradient("L").resize((w, h)).transpose(Image.FLIP_TOP_BOTTOM)
    mask = Image.new("L", (w, H_), 0)
    mask.paste(grad.point(lambda v: v * strength // 255), (0, 0))
    return Image.composite(Image.new("RGBA", (w, H_), (28, 22, 18, 255)), img.convert("RGBA"), mask)


def tiny_credit(img, key, x_right, y):
    d = ImageDraw.Draw(img)
    f = F(22, 500)
    t = f"사진 {credit_of(key)}"
    d.text((x_right - tw(d, t, f), y), t, font=f, fill=(255, 255, 255, 200))
    return img


def brand(img, x, y, size=28):
    d = ImageDraw.Draw(img)
    d.text((x, y), "미공맘 온더로드", font=F(size, 900), fill=WHITE)
    return img


def card(seg: dict, product_line: str) -> Image.Image:
    img = photo_fill(seg["photo"], (RW, RH), seg.get("photo_focus_y", 0.5)).convert("RGBA")
    img = top_shade(shade(img, 0.30, 245))
    img = brand(img, SIDE, TOP - 80)
    img = tiny_credit(img, seg["photo"], RW - SIDE, TOP - 74)
    d = ImageDraw.Draw(img)
    x0, w = SIDE, RW - 2 * SIDE
    # 아래에서 위로 쌓기: 출처 → 메모 → 표기 상자 → 큰 답 → 번호
    y = RH - BOTTOM
    sf = F(24, 500)
    src = wrap(d, product_line, sf, w)[:2]
    y -= len(src) * 32
    draw_lines(d, src, sf, x0, y, 32, (230, 220, 210))
    y -= 26
    if seg.get("note"):
        nl, nf, nlh = fit(d, seg["note"], w, 50, 36, 26, 500)
        y -= len(nl) * nlh
        draw_lines(d, nl, nf, x0, y, nlh, PEACH)
        y -= 22
    ql, qf, qlh = fit(d, seg["quote"], w - 64, 170, 40, 28, 700, 1.34)
    box_h = 70 + len(ql) * qlh + 26
    y -= box_h
    img = rrect(img, (x0, y, x0 + w, y + box_h), (255, 250, 242, 236), 28)
    d = ImageDraw.Draw(img)
    d.text((x0 + 32, y + 22), seg.get("quote_label", "판매 페이지 표기"), font=F(26, 900), fill=CLAY)
    draw_lines(d, ql, qf, x0 + 32, y + 66, qlh, INK)
    y -= 34
    bl, bf, blh = fit(d, seg["big"], w, 250, 108, 60, 900, 1.12)
    y -= len(bl) * blh
    draw_lines(d, bl, bf, x0, y, blh, WHITE)
    y -= 24
    nf2 = F(40, 900)
    lab = f"{seg['num']}  {seg['label']}"
    y -= 52
    d.text((x0, y), seg["num"], font=F(44, 900), fill=PEACH)
    d.text((x0 + tw(d, seg["num"], F(44, 900)) + 18, y + 4), seg["label"], font=nf2, fill=WHITE)
    assert y > TOP + 200, f"{seg['id']}: 글이 너무 길어 사진을 가림"
    return img.convert("RGB")


def cta(seg: dict, footer: str) -> Image.Image:
    img = photo_fill(seg["photo"], (RW, RH), seg.get("photo_focus_y", 0.5)).convert("RGBA")
    img = top_shade(shade(img, 0.18, 248))
    img = brand(img, SIDE, TOP - 80)
    img = tiny_credit(img, seg["photo"], RW - SIDE, TOP - 74)
    d = ImageDraw.Draw(img)
    x0, w = SIDE, RW - 2 * SIDE
    y = RH - BOTTOM
    sf = F(24, 500)
    src = wrap(d, footer, sf, w)[:3]
    y -= len(src) * 32
    draw_lines(d, src, sf, x0, y, 32, (230, 220, 210))
    y -= 30 + 104
    img = rrect(img, (x0, y, x0 + w, y + 104), (*WHITE, 255), 52)
    d = ImageDraw.Draw(img)
    al, af, alh = fit(d, seg["action_line"], w - 80, 80, 42, 28, 900)
    draw_lines(d, al, af, x0, y + (104 - alh) // 2 - 2, alh, INK, center_w=w)
    y -= 36
    rows = seg["bullets"]
    rh = 78
    y -= len(rows) * rh
    for i, b in enumerate(rows, 1):
        yy = y + (i - 1) * rh
        k, _, v = b.partition(" · ")
        d.text((x0, yy + 14), f"{i:02d}", font=F(40, 900), fill=PEACH)
        d.text((x0 + 90, yy + 16), k, font=F(38, 900), fill=WHITE)
        vl, vf, _ = fit(d, v, w - 290, 50, 38, 26, 500)
        d.text((x0 + 290, yy + 16), vl[0], font=vf, fill=WHITE)
        if i < len(rows):
            d.line((x0, yy + rh - 2, x0 + w, yy + rh - 2), fill=(255, 255, 255, 70), width=2)
    y -= 30
    tl, tf, tlh = fit(d, seg["title"], w, 200, 84, 56, 900, 1.12)
    y -= len(tl) * tlh
    draw_lines(d, tl, tf, x0, y, tlh, WHITE)
    return img.convert("RGB")


# ── 장면 컷 위에 얹는 투명 오버레이 (AI 라벨 + 큰 자막) ────────────
def scene_overlay(seg: dict, ai: bool = True) -> Image.Image:
    img = Image.new("RGBA", (RW, RH), (0, 0, 0, 0))
    # 아래쪽 그라데이션
    grad = Image.linear_gradient("L").resize((RW, RH // 2)).point(lambda v: int(v * 0.85))
    sh = Image.new("RGBA", (RW, RH // 2), (28, 22, 18, 255))
    sh.putalpha(grad)
    img.alpha_composite(sh, (0, RH // 2))
    tg = Image.linear_gradient("L").resize((RW, 300)).transpose(Image.FLIP_TOP_BOTTOM).point(lambda v: int(v * 0.55))
    th = Image.new("RGBA", (RW, 300), (28, 22, 18, 255))
    th.putalpha(tg)
    img.alpha_composite(th, (0, 0))
    img = brand(img, SIDE, TOP - 80)
    d = ImageDraw.Draw(img)
    if ai:
        lab = "AI 연출 장면"
        lf = F(30, 700)
        img = rrect(img, (SIDE, TOP - 30, SIDE + tw(d, lab, lf) + 40, TOP + 22), (0, 0, 0, 150), 26)
        d = ImageDraw.Draw(img)
        d.text((SIDE + 20, TOP - 28), lab, font=lf, fill=WHITE)
    w = RW - 2 * SIDE
    ls, f, lh = fit(d, seg["subtitle"], w, 400, 96, 56, 900, 1.15)
    y = RH - BOTTOM - len(ls) * lh
    draw_lines(d, ls, f, SIDE, y, lh, WHITE)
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
    src_line = ad.get("source_line") or f"정보: {prod['seller']} 상품 페이지 표기 · {ad['facts_checked']} 확인 · {prod['disclosure']} · 사진은 참고용(실제 상품 아님)"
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
                o = tiny_credit(o, s["photo"], RW - SIDE, TOP - 74)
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


# ── 1080x1080 피드 한 장 (v2: 사진 전체 + 아래 정보) ─────────────
def feed(fd: dict) -> Image.Image:
    S, M = 1080, 60
    img = photo_fill(fd["photo"], (S, S), fd.get("photo_focus_y", 0.4)).convert("RGBA")
    img = top_shade(shade(img, 0.12, 250), 260, 170)
    d = ImageDraw.Draw(img)
    w = S - 2 * M
    d.text((M, M - 6), fd.get("kicker", "미공맘 온더로드 · 사기 전 체크"), font=F(28, 900), fill=PEACH)
    tl, tf, tlh = fit(d, fd["title"], w, 190, 80, 56, 900, 1.1)
    y = draw_lines(d, tl, tf, M, M + 44, tlh, WHITE)
    # 정보 5줄 (아래에서 위로)
    yb = S - M - 30
    fl = wrap(d, fd["footer"], F(20, 500), w)[:2]
    draw_lines(d, fl, F(20, 500), M, S - 22 - len(fl) * 26, 26, (225, 215, 205))
    yb = S - 22 - len(fl) * 26 - 22 - 76
    img = rrect(img, (M, yb, S - M, yb + 76), (*WHITE, 255), 38)
    d = ImageDraw.Draw(img)
    al, af, alh = fit(d, fd["action_line"], w - 60, 60, 36, 24, 900)
    draw_lines(d, al, af, M, yb + (76 - alh) // 2 - 2, alh, INK, center_w=w)
    rh = 74
    y0 = yb - 20 - len(fd["rows"]) * rh
    kf = F(36, 900)
    kv = 80 + max(tw(d, r[0], kf) for r in fd["rows"]) + 30
    for i, (k, v) in enumerate(fd["rows"], 1):
        yy = y0 + (i - 1) * rh
        d.text((M, yy + 12), f"{i:02d}", font=F(38, 900), fill=PEACH)
        d.text((M + 80, yy + 14), k, font=kf, fill=WHITE)
        vl, vf, _ = fit(d, v, w - kv, 50, 36, 24, 500)
        d.text((M + kv, yy + 14), vl[0], font=vf, fill=WHITE)
        if i < len(fd["rows"]):
            d.line((M, yy + rh - 2, S - M, yy + rh - 2), fill=(255, 255, 255, 70), width=2)
    img = tiny_credit(img, fd["photo"], S - M, M - 2)
    return img.convert("RGB")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("사용: python ads/make_ad.py ads/<편 폴더>")
    build(Path(sys.argv[1]).resolve())
