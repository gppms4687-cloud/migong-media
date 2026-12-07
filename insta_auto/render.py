"""캐러셀(1080x1080 JPEG)과 릴스(1080x1920 MP4) 렌더링.

- 표지: 외부 도구로 만든 '파스텔 3D 클레이' 이미지를 넣으면 그 위에 한글 제목을 얹는다.
  이미지가 없으면 파스텔 그라데이션 배경으로 대신한다. (이미지 생성 자체는 이 코드 범위 밖)
- 본문: 사진 카드(사진+출처) 또는 텍스트 카드(소제목+항목+출처).
- 모든 글자는 SAFE_MARGIN_PX(기본 64px, 규칙상 최소 5px) 안쪽에만 그린다.
- 릴스: 슬라이드마다 '01 · 소제목' 굵은 자막 + 하단 반투명 크림 바, 무음 AAC 트랙 포함.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from . import config as C
from .metadata import clean_image, save_clean_jpeg

W, H = C.CAROUSEL_SIZE


# ── 글꼴/줄바꿈 도우미 ──────────────────────────────────────
def font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(C.find_font(bold), size)


def text_w(draw: ImageDraw.ImageDraw, s: str, f) -> int:
    l, _, r, _ = draw.textbbox((0, 0), s, font=f)
    return r - l


def wrap(draw: ImageDraw.ImageDraw, text: str, f, max_w: int) -> list[str]:
    """한국어는 띄어쓰기 단위로 우선 줄바꿈, 한 단어가 너무 길면 글자 단위로 자른다."""
    lines: list[str] = []
    for para in text.split("\n"):
        cur = ""
        for word in para.split(" "):
            cand = (cur + " " + word).strip()
            if text_w(draw, cand, f) <= max_w:
                cur = cand
                continue
            if cur:
                lines.append(cur)
            cur = ""
            for ch in word:
                if text_w(draw, cur + ch, f) <= max_w:
                    cur += ch
                else:
                    lines.append(cur)
                    cur = ch
        lines.append(cur)
    return lines


def fit_text(draw, text, max_w, max_h, start, minimum=28, bold=True, spacing=1.3):
    """박스 안에 들어갈 때까지 글자 크기를 줄인다. (lines, font, line_h) 반환."""
    size = start
    while size >= minimum:
        f = font(size, bold)
        lines = wrap(draw, text, f, max_w)
        lh = int(size * spacing)
        if len(lines) * lh <= max_h:
            return lines, f, lh
        size -= 2
    f = font(minimum, bold)
    return wrap(draw, text, f, max_w), f, int(minimum * spacing)


def cover_crop(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    return ImageOps.fit(clean_image(img), size, Image.LANCZOS, centering=(0.5, 0.5))


def pastel_bg(size, idx=0) -> Image.Image:
    a = C.PASTELS[idx % len(C.PASTELS)]
    b = C.PASTELS[(idx + 1) % len(C.PASTELS)]
    w, h = size
    grad = Image.linear_gradient("L").resize((w, h))
    return Image.composite(Image.new("RGB", size, b), Image.new("RGB", size, a), grad)


def rounded_panel(base: Image.Image, box, fill_rgba, radius=36):
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(overlay).rounded_rectangle(box, radius=radius, fill=fill_rgba)
    return Image.alpha_composite(base.convert("RGBA"), overlay)


# ── 캐러셀 슬라이드 ─────────────────────────────────────────
def render_cover(title: str, subtitle: str | None, image: Path | None, idx=0) -> Image.Image:
    m = C.SAFE_MARGIN_PX
    base = cover_crop(Image.open(image), (W, H)) if image else pastel_bg((W, H), idx)
    d = ImageDraw.Draw(base)
    panel_h = 330 if subtitle else 260
    box = (m, H - m - panel_h, W - m, H - m)
    out = rounded_panel(base, box, (*C.CREAM, 225))
    d = ImageDraw.Draw(out)
    pad = 36
    inner_w = box[2] - box[0] - pad * 2
    title_h = panel_h - pad * 2 - (70 if subtitle else 0)
    lines, f, lh = fit_text(d, title, inner_w, title_h, 76)
    y = box[1] + pad
    for ln in lines:
        d.text((box[0] + pad, y), ln, font=f, fill=C.INK)
        y += lh
    if subtitle:
        fs = font(38, bold=False)
        d.text((box[0] + pad, box[3] - pad - 46), subtitle, font=fs, fill=(110, 98, 88))
    return out.convert("RGB")


def _credit(d: ImageDraw.ImageDraw, credit: str, y_bottom: int, on_dark=False, x: int | None = None):
    m = C.SAFE_MARGIN_PX if x is None else x
    f = font(24, bold=False)
    lines = wrap(d, credit, f, W - 2 * m)[:2]
    y = y_bottom - len(lines) * 32
    for ln in lines:
        d.text((m, y), ln, font=f, fill=(245, 240, 232) if on_dark else (120, 110, 100))
        y += 32


def render_photo(image: Path, heading: str, body: str | None, credit: str) -> Image.Image:
    """사진 카드: 위쪽 사진, 아래쪽 크림 영역에 소제목/설명/출처."""
    m = C.SAFE_MARGIN_PX
    canvas = Image.new("RGB", (W, H), C.CREAM)
    photo_h = 640
    photo = cover_crop(Image.open(image), (W - 2 * m, photo_h))
    mask = Image.new("L", photo.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, *photo.size), radius=28, fill=255)
    canvas.paste(photo, (m, m), mask)
    d = ImageDraw.Draw(canvas)
    y = m + photo_h + 28
    area_h = H - y - m - 70
    hl, hf, hlh = fit_text(d, heading, W - 2 * m, 140, 54)
    for ln in hl:
        d.text((m, y), ln, font=hf, fill=C.INK)
        y += hlh
    if body:
        bl, bf, blh = fit_text(d, body, W - 2 * m, max(60, area_h - len(hl) * hlh), 36, bold=False)
        for ln in bl:
            d.text((m, y + 6), ln, font=bf, fill=(85, 76, 68))
            y += blh
    _credit(d, credit, H - m)
    return canvas


def render_card(heading: str, bullets: list[str], credit: str, idx=0) -> Image.Image:
    """텍스트 카드: 파스텔 배경 + 크림 패널 + 소제목 + 항목."""
    m = C.SAFE_MARGIN_PX
    base = pastel_bg((W, H), idx)
    out = rounded_panel(base, (m, m, W - m, H - m), (*C.CREAM, 240))
    d = ImageDraw.Draw(out)
    pad = 48
    x, y = m + pad, m + pad
    inner_w = W - 2 * (m + pad)
    hl, hf, hlh = fit_text(d, heading, inner_w, 200, 62)
    for ln in hl:
        d.text((x, y), ln, font=hf, fill=C.INK)
        y += hlh
    y += 24
    avail = H - m - pad - 80 - y
    body = "\n".join(f"• {b}" for b in bullets)
    bl, bf, blh = fit_text(d, body, inner_w, avail, 50, bold=False, spacing=1.5)
    for ln in bl:
        d.text((x, y), ln, font=bf, fill=(70, 62, 55))
        y += blh
    _credit(d, credit, H - m - 28, x=m + pad)
    return out.convert("RGB")


def render_slide(slide: dict, post_dir: Path, idx: int) -> Image.Image:
    t = slide["type"]
    img = (post_dir / slide["image"]) if slide.get("image") else None
    if t == "cover":
        return render_cover(slide["title"], slide.get("subtitle"), img, idx)
    if t == "photo":
        return render_photo(img, slide["heading"], slide.get("body"), slide["credit"])
    if t == "card":
        return render_card(slide["heading"], slide.get("bullets", []), slide["credit"], idx)
    raise ValueError(f"알 수 없는 슬라이드 type: {t}")


def render_carousel(post: dict, post_dir: Path, out_dir: Path) -> list[Path]:
    paths = []
    for i, s in enumerate(post["slides"], 1):
        if s["type"] == "prebuilt":
            dest = out_dir / f"slide_{i:02d}.jpg"
            source = post_dir / s["image"]
            if not source.is_file():
                raise FileNotFoundError(source)
            if source.resolve() != dest.resolve():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, dest)
            paths.append(dest)
            continue
        if s["type"] != "cover" and not s.get("credit"):
            raise ValueError(f"{i}번 슬라이드에 출처(credit)가 없습니다. 규칙상 표지 이후 슬라이드는 출처 표기 필수.")
        img = render_slide(s, post_dir, i)
        assert img.size == C.CAROUSEL_SIZE
        paths.append(save_clean_jpeg(img, out_dir / f"slide_{i:02d}.jpg"))
    return paths


# ── 릴스 ───────────────────────────────────────────────────
def reel_frame(slide_img: Image.Image, subtitle: str | None) -> Image.Image:
    """9:16 프레임. 슬라이드 아래에 자막 바를 두고, 화면 아래 UI(캡션·버튼)에 가리지 않도록 하단 약 470px은 비운다."""
    RW, RH = C.REEL_SIZE
    bg = slide_img.resize((RW, RH)).filter(ImageFilter.GaussianBlur(40))
    bg = Image.blend(bg, Image.new("RGB", (RW, RH), (120, 108, 98)), 0.35)
    top = 190
    bg.paste(slide_img.resize((RW, RW)), (0, top))
    frame = bg.convert("RGBA")
    if subtitle:
        side = 120  # 오른쪽 좋아요/댓글 버튼 영역을 피하는 좌우 여백
        d0 = ImageDraw.Draw(frame)
        lines, f, lh = fit_text(d0, subtitle, RW - 2 * side - 64, 2 * 66, 54, minimum=34)
        bar_h = len(lines) * lh + 48
        bar_top = top + RW + 36
        bar_bottom = min(bar_top + bar_h, RH - 470)
        box = (side, bar_bottom - bar_h, RW - side, bar_bottom)
        frame = rounded_panel(frame, box, (*C.CREAM, 225), radius=30)
        d = ImageDraw.Draw(frame)
        y = box[1] + 24
        for ln in lines:
            w = text_w(d, ln, f)
            d.text(((RW - w) // 2, y), ln, font=f, fill=C.INK)
            y += lh
    return frame.convert("RGB")


def render_reel(slide_paths: list[Path], subtitles: list[str | None], out: Path, sec_per_slide: float = 3.0) -> Path:
    """슬라이드 이미지 + 번호 자막으로 MP4 생성. H.264/AAC, 30fps, faststart (인스타 릴스 권장 사양)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        frames = []
        for i, (p, sub) in enumerate(zip(slide_paths, subtitles)):
            fp = Path(tmp) / f"f{i:02d}.png"
            reel_frame(Image.open(p).convert("RGB"), sub).save(fp)
            frames.append(fp)
        cmd = ["ffmpeg", "-y", "-loglevel", "error"]
        for fp in frames:
            cmd += ["-loop", "1", "-t", str(sec_per_slide), "-framerate", "30", "-i", str(fp)]
        total = sec_per_slide * len(frames)
        cmd += ["-f", "lavfi", "-t", str(total), "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
        n = len(frames)
        chain = "".join(f"[{i}:v]" for i in range(n)) + f"concat=n={n}:v=1:a=0,format=yuv420p[v]"
        cmd += [
            "-filter_complex", chain, "-map", "[v]", "-map", f"{n}:a",
            "-c:v", "libx264", "-profile:v", "high", "-r", "30", "-g", "60", "-flags", "+cgop",
            "-b:v", "6M", "-maxrate", "8M", "-bufsize", "12M",
            "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
            "-map_metadata", "-1", "-movflags", "+faststart", "-shortest", str(out),
        ]
        subprocess.run(cmd, check=True)
    return out


def reel_subtitles(post: dict) -> list[str | None]:
    """reel.subtitles 가 없으면 슬라이드 소제목을 그대로 쓴다. 번호는 '01 ·' 형식으로 강제."""
    subs = post.get("reel", {}).get("subtitles")
    if subs is None:
        subs = [s.get("title") if s["type"] == "cover" else s.get("heading") for s in post["slides"]]
    fixed = []
    n = 0
    for i, s in enumerate(subs):
        if s is None:
            fixed.append(None)
            continue
        if i == 0 and post["slides"][0]["type"] == "cover":
            fixed.append(s)
            continue
        n += 1
        body = re.sub(r"^\s*\d{1,2}\s*[·.)]\s*", "", s)
        fixed.append(f"{n:02d} · {body}")
    return fixed
