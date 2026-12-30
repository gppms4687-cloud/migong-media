"""Photo play cards and 9:16 scene renderer (2026-12-16). No network calls.

공주 선택(2026-12-16, Gamma 시안 '이 스타일로 가기'): 카테고리 색 바탕 위에
밝은 카드 패널, 위쪽에 둥근 실사 사진과 훅 스티커, 아래에 굵은 제목,
라벨이 굵은 정보 줄, 팁 상자, 출처·날짜와 계정명을 둔다.
사진 영역은 (64,128)~(1016,792)로, editorial.card_photo 검사 영역
(100,390)~(980,780)을 완전히 덮는다.
"""
import subprocess
from tempfile import TemporaryDirectory
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps
from .render import fit_text
from .editorial import need

INK, GREY, PANEL, WHITE = "#1b1b27", "#6b6e80", "#f9f9ff", "#ffffff"
# 카테고리별 바탕색. 시안: 나들이 파랑(미술관), 생활정보 빨강(호텔 케이크).
THEME = {
    "나들이": "#5c73e6",
    "여행": "#1f9e95",
    "생활정보": "#d8434a",
    "여행·생활용품": "#ee8a2f",
    "혜택": "#e2558f",
    "안전건강": "#3b8c5c",
}
DEFAULT = "#5c73e6"
# 이전 이름을 쓰는 코드와의 호환
SAGE, HAIR = DEFAULT, "#e3e6f5"


def theme(post):
    return THEME.get((post.get("editorial") or {}).get("category"), DEFAULT)


def tint(color, amount):
    """color를 흰색 쪽으로 섞는다(amount 0~1, 1이면 원색)."""
    c = tuple(int(color[i:i+2], 16) for i in (1, 3, 5))
    return tuple(round(255 - (255 - v) * amount) for v in c)


def words(d, box, text, size, minimum=32, lines=1, color=INK, bold=True, anchor="lm"):
    x,y,w,h = box
    rows, face, step = fit_text(d, text, w, h, size, minimum, bold=bold)
    need(text.strip() and len(rows) <= lines and len(rows)*step <= h and
         all(d.textlength(row, font=face) <= w for row in rows), "문구 길이 조정 필요 " + text)
    for i,row in enumerate(rows):
        yy = y+(h-len(rows)*step)//2+i*step+step//2
        if anchor == "rm":
            d.text((x+w, yy), row, font=face, fill=color, anchor="rm")
        elif anchor == "c":
            d.text((x+w//2, yy), row, font=face, fill=color, anchor="mm")
        else:
            d.text((x, yy), row, font=face, fill=color, anchor="lm")
    return max(d.textlength(r, font=face) for r in rows)


def flower(d,x,y,color=DEFAULT):
    d.ellipse((x-7,y-7,x+7,y+7), color)


def rounded(im, size, radius):
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0,0,size[0]-1,size[1]-1), radius, 255)
    return mask


def card(post, folder, i):
    s = post["slides"][i-1]
    accent = theme(post)
    im = Image.new("RGB",(1080,1350),accent)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((36,36,1043,1313), 44, PANEL)
    # 상단: 묶음명(카테고리 색) + 번호 알약
    words(d,(64,60,760,52),post["series"],32,24,color=accent)
    d.rounded_rectangle((878,62,1016,110), 24, accent)
    words(d,(878,62,138,48),f"{i:02}/05",28,22,color=WHITE,anchor="c")
    # 큰 실사 사진(둥근 모서리)
    box = (952, 664)
    photo = ImageOps.fit(Image.open(folder/s["image"]).convert("RGB"), box, Image.LANCZOS)
    im.paste(photo, (64,128), rounded(im, box, 32))
    # 훅 스티커: 사진 왼쪽 위(검사 영역 밖)
    rows, face, _ = fit_text(d, s["hook"], 760, 48, 30, 24)
    text_w = int(max(d.textlength(r, font=face) for r in rows)) + 4
    need(len(rows) == 1 and text_w <= 760, "문구 길이 조정 필요 " + s["hook"])
    d.rounded_rectangle((88,154,88+text_w+52,210), 28, WHITE, outline=accent, width=3)
    words(d,(114,158,text_w,48),s["hook"],30,24,color=accent)
    # 제목
    words(d,(64,806,952,104),s["heading"],56,40,lines=2)
    # 정보 줄: 점 + 굵은 라벨(카테고리 색) + 값
    need(3 <= len(s["facts"]) <= 4, "정보칸 3~4개")
    y = 920
    step = 58 if len(s["facts"]) == 4 else 70
    for key,value in s["facts"]:
        d.ellipse((66,y+step//2-6,78,y+step//2+6), accent)
        words(d,(94,y+4,210,step-8),key,32,24,color=accent)
        words(d,(316,y+4,700,step-8),value,34,26,bold=False)
        y += step
    # 팁 상자
    d.rounded_rectangle((64,1158,1016,1220), 20, tint(accent, 0.14))
    d.rounded_rectangle((80,1170,154,1208), 19, accent)
    words(d,(80,1170,74,38),"TIP",22,18,color=WHITE,anchor="c")
    words(d,(170,1162,830,54),s["tip"],30,24)
    # 출처·날짜, 계정명, 마지막 장 저장 권유
    words(d,(64,1228,952,32),s["credit"],22,18,color=GREY,bold=False)
    words(d,(64,1262,440,40),"@migongmom_on_the_road",26,22,color=GREY)
    if i == 5:
        words(d,(516,1262,500,40),post["card_cta"],28,22,color=accent,anchor="rm")
    return im

def reel(post, folder, target):
    slides, cfg = post["slides"], post["reel"]
    long = post["editorial"].get("long_form", False)
    scenes = [(0, post["caption"]["hook"], slides[0])]
    for i,s in enumerate(slides,1):
        scenes.append((i,s["subtitle"],s))
        if long:
            scenes.append((i,s["tip"],s))
    scenes.append((6,post["caption"]["cta"].replace("👉","").strip(),slides[-1]))
    short = post["editorial"].get("short_form") is True and not long
    seconds = 2 if short else (4 if long else 3)
    base = ["ffmpeg","-nostdin","-v","error","-y","-filter_complex_threads","2"]
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for n,(i,label,s) in enumerate(scenes):
            # 포토 플레이: 카테고리 색 띠 + 큰 사진 창(투명) + 아래 밝은 패널 자막
            accent = theme(post)
            layer = Image.new("RGBA",(1080,1920),accent)
            d = ImageDraw.Draw(layer)
            d.rectangle((0,300,1080,1240),(0,0,0,0))
            d.rounded_rectangle((0,1210,1079,1919),48,PANEL)
            words(d,(72,120,800,60),post["series"],38,28,color=WHITE)
            badge = "궁금해요" if not i else ("기억해요" if i==6 else f"{i:02}/05")
            d.rounded_rectangle((72,1282,292,1342),30,accent)
            words(d,(72,1282,220,60),badge,32,24,color=WHITE,anchor="c")
            words(d,(72,1370,936,190),label,62,42,2)
            d.rounded_rectangle((72,1586,200,1596),5,accent)
            words(d,(72,1640,700,52),"@migongmom_on_the_road",30,24,color=GREY)
            layer.save(root/"layer.png")
            frames = seconds*30
            if s.get("clip"):
                src = ["-stream_loop","-1","-i",str(folder/s["clip"])]
                motion = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30"
            else:
                src = ["-i",str(folder/s["image"])]
                motion = ("scale=2160:3840:force_original_aspect_ratio=increase,crop=2160:3840,"
                          f"zoompan=z='1+0.14*on/{frames}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d={frames}:s=1080x1920:fps=30")
            overlay_x = "0" if short else "-min(1,max(0,1-t/0.48))*980"
            graph = "[0:v]"+motion+f"[bg];[bg][1:v]overlay=x='{overlay_x}':y=0:format=auto,format=yuv420p"
            subprocess.run(base+src+["-i",str(root/"layer.png"),"-filter_complex",graph,
                "-an","-frames:v",str(frames),"-c:v","libx264","-threads","3","-preset","veryfast",
                "-crf","21","-map_metadata","-1",str(root/f"{n}.mp4")],check=True)
        (root/"list").write_text("".join(f"file '{n}.mp4'\n" for n in range(len(scenes))))
        cmd = base+["-f","concat","-safe","1","-i",str(root/"list")]
        # 음성 금지(2026-12-13): narration/auto_voice 설정이 있어도 음성을 넣지 않는다.
        # 무료 배경음악 풀에서 무작위 선택해 낮은 볼륨으로 넣고, 실패하면 무음 폴백.
        total = seconds*len(scenes)
        try:
            from .music import write_music_bed
            bed = root/"music.wav"
            info = write_music_bed(bed, total, seed=post.get("series") or str(target))
            cmd += ["-i",str(bed),"-map","0:v","-map","1:a:0","-c:a","aac","-ar","48000","-b:a","128k"]
        except Exception:
            info = {"track": None, "license": None, "voice": False, "fallback": "silent"}
            cmd += ["-f","lavfi","-t",str(total),"-i","anullsrc=channel_layout=stereo:sample_rate=48000",
                    "-map","0:v","-map","1:a:0","-c:a","aac","-ar","48000","-b:a","128k"]
        subprocess.run(cmd+["-c:v","copy","-map_metadata","-1","-movflags","+faststart",str(target)],check=True)
        # 묶음 검수용 곡·라이선스 기록 (공개 게시 파일이 아님)
        try:
            import json
            Path(str(target)+".music.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass


def inventory_sheet(plan, folder, out):
    """Prepare only. An operator confirms the actual public inventory later."""
    from .extras import render_inpock_thumb
    items = plan.get("inventory", [])
    rows = ["# 인포크 공개 목록 대조", "등록과 이동은 별도 확인이 필요합니다."]
    products = [i for i in items if i["kind"] != "free"]
    if all(i.get("registered_at") for i in products):
        products.sort(key=lambda i:i["registered_at"])
    else:
        products.reverse()
    old = [i for i in products if not i.get("featured")]
    rows.extend("보관 후보 · "+i["name"] for i in old[:max(0,len(products)-10)])
    for i,item in enumerate(items,1):
        if item.get("featured"):
            rows.append(f'{item["section"]} / {item["name"]} / {item["url"]}')
            if item.get("image"):
                render_inpock_thumb(folder/item["image"],out/f"product_{i:02}.jpg")
    (out/"inventory.md").write_text("\n".join(rows),encoding="utf-8")
