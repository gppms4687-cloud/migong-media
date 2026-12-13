"""B-minimal 4:5 cards and 9:16 scene renderer (2026-12-12). No network calls.

White background, large real photo, clean small text, sage accent
(#5A826E), hairlines (#E6E6E6) — matching draft 1 reel v3-minimal.
"""
import subprocess
from tempfile import TemporaryDirectory
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps
from .render import fit_text
from .editorial import need

INK, CREAM, BUTTER, GREEN = "#202226", "#ffffff", "#5a826e", "#eef3f0"
GREY, SAGE, HAIR = "#787c80", "#5a826e", "#e6e6e6"


def words(d, box, text, size, minimum=32, lines=1, color=INK):
    x,y,w,h = box
    rows, face, step = fit_text(d, text, w, h, size, minimum)
    need(text.strip() and len(rows) <= lines and len(rows)*step <= h and
         all(d.textlength(row, font=face) <= w for row in rows), "문구 길이 조정 필요 " + text)
    for i,row in enumerate(rows):
        d.text((x, y+(h-len(rows)*step)//2+i*step+step//2), row, font=face, fill=color, anchor="lm")


def flower(d,x,y):
    # B 미니멀: 여백에만 두는 작은 세이지 점 하나
    d.ellipse((x-7,y-7,x+7,y+7), SAGE)


def card(post, folder, i):
    s = post["slides"][i-1]
    im = Image.new("RGB",(1080,1350),CREAM)
    d = ImageDraw.Draw(im)
    # 상단: 작은 묶음명(세이지) + 번호(회색) + 얇은 구분선
    words(d,(65,48,760,52),post["series"],32,26,color=SAGE)
    words(d,(880,48,135,52),f"{i:02} / 05",30,24,color=GREY)
    d.line((65,116,1015,116),fill=HAIR,width=2)
    # 제목·훅: 작고 정돈되게, 왼쪽 정렬
    words(d,(65,132,950,104),s["heading"],58,40)
    words(d,(65,244,950,58),s["hook"],34,28,color=GREY)
    # 큰 실제 사진
    photo = ImageOps.fit(Image.open(folder/s["image"]).convert("RGB"),(950,520))
    im.paste(photo,(65,322))
    d.line((65,842,1015,842),fill=HAIR,width=2)
    # 정보: 둥근 칸 대신 키(세이지 작은 글씨)/값 텍스트와 구분선
    need(3 <= len(s["facts"]) <= 4, "정보칸 3~4개")
    for j,(key,value) in enumerate(s["facts"]):
        x,y = 65+j%2*483,858+j//2*108
        width = 950 if j==2 and len(s["facts"])==3 else 466
        words(d,(x,y,width-17,40),key,27,24,color=SAGE)
        words(d,(x,y+40,width-17,56),value,36,28)
    d.line((65,1086,1015,1086),fill=HAIR,width=2)
    words(d,(65,1098,950,64),s["tip"],34,27,color=SAGE)
    words(d,(65,1174,950,44),s["credit"],24,20,color=GREY)
    words(d,(65,1240,440,52),"@migongmom_on_the_road",28,23,color=GREY)
    if i == 5:
        words(d,(516,1240,499,52),post["card_cta"],32,25,color=SAGE)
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
    seconds = 4 if long else 3
    base = ["ffmpeg","-nostdin","-v","error","-y","-filter_complex_threads","2"]
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for n,(i,label,s) in enumerate(scenes):
            # B 미니멀: 흰 바탕 + 큰 사진 창(투명) + 아래 정돈된 자막
            layer = Image.new("RGBA",(1080,1920),(255,255,255,255))
            d = ImageDraw.Draw(layer)
            d.rectangle((0,300,1080,1240),(0,0,0,0))
            words(d,(72,120,800,60),post["series"],36,28,color=SAGE)
            flower(d,980,150)
            d.line((72,210,1008,210),fill=HAIR,width=2)
            badge = "궁금해요" if not i else ("기억해요" if i==6 else f"{i:02} / 05")
            words(d,(72,1290,700,58),badge,36,28,color=SAGE)
            words(d,(72,1360,936,190),label,62,42,2)
            d.line((72,1590,200,1590),fill=SAGE,width=6)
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
            graph = "[0:v]"+motion+"[bg];[bg][1:v]overlay=x='-min(1,max(0,1-t/0.48))*980':y=0:format=auto,format=yuv420p"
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
