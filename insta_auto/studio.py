"""Original 4:5 magazine cards and 9:16 scene renderer. No network calls."""
import subprocess
from tempfile import TemporaryDirectory
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps
from .render import fit_text
from .editorial import need

INK, CREAM, BUTTER, GREEN = "#39334c", "#fff8ea", "#ffe181", "#d9edb7"


def words(d, box, text, size, minimum=32, lines=1, color=INK):
    x,y,w,h = box
    rows, face, step = fit_text(d, text, w, h, size, minimum)
    need(text.strip() and len(rows) <= lines and len(rows)*step <= h and
         all(d.textlength(row, font=face) <= w for row in rows), "문구 길이 조정 필요 " + text)
    for i,row in enumerate(rows):
        d.text((x, y+(h-len(rows)*step)//2+i*step+step//2), row, font=face, fill=color, anchor="lm")


def flower(d,x,y):
    for dx,dy in [(-29,0),(29,0),(0,29),(0,-29)]:
        d.ellipse((x+dx-23,y+dy-23,x+dx+23,y+dy+23), "#ffb6a4")
    d.ellipse((x-30,y-30,x+30,y+30),BUTTER)
    for a in (-10,10):
        d.ellipse((x+a-3,y-8,x+a+3,y),INK)
    d.arc((x-9,y-2,x+9,y+11),10,170,INK,3)


def card(post, folder, i):
    s = post["slides"][i-1]
    im = Image.new("RGB",(1080,1350),CREAM)
    d = ImageDraw.Draw(im)
    for y in range(16,1350,36):
        for x in range(16,1080,36):
            d.ellipse((x,y,x+3,y+3),"#f4e4cb")
    d.rounded_rectangle((60,54,805,135),40,BUTTER)
    words(d,(94,54,680,81),post["series"],40)
    words(d,(834,54,127,81),f"{i:02}/05",36)
    flower(d,995,94)
    words(d,(65,151,948,110),s["heading"],76,48)
    words(d,(67,270,948,72),s["hook"],42)
    photo = ImageOps.fit(Image.open(folder/s["image"]).convert("RGB"),(950,450))
    mask = Image.new("L",photo.size)
    ImageDraw.Draw(mask).rounded_rectangle((0,0,949,449),48,255)
    im.paste(photo,(65,362),mask)
    need(3 <= len(s["facts"]) <= 4, "정보칸 3~4개")
    for j,(key,value) in enumerate(s["facts"]):
        x,y = 65+j%2*483,834+j//2*130
        width = 950 if j==2 and len(s["facts"])==3 else 466
        d.rounded_rectangle((x,y,x+width,y+118),26,"white")
        words(d,(x+21,y+4,424,48),key,30,27,color="#865333")
        words(d,(x+21,y+48,width-42,62),value,40)
    d.rounded_rectangle((65,1100,1015,1182),36,GREEN)
    words(d,(94,1100,892,82),s["tip"],38)
    words(d,(66,1189,948,50),s["credit"],25,21)
    words(d,(66,1248,440,53),"@migongmom_on_the_road",29,24)
    if i == 5:
        words(d,(516,1248,500,53),post["card_cta"],34,26)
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
            layer = Image.new("RGBA",(1080,1920))
            d = ImageDraw.Draw(layer)
            d.rounded_rectangle((78,265,920,365),46,BUTTER)
            words(d,(110,265,690,100),post["series"],46)
            flower(d,871,315)
            d.rounded_rectangle((76,1170,948,1468),48,CREAM)
            badge = "궁금해요" if not i else ("기억해요" if i==6 else f"{i:02} / 05")
            words(d,(125,1196,720,66),badge,40,color="#965037")
            words(d,(124,1264,780,176),label,64,44,2)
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
        if not cfg.get("narration") and cfg.get("auto_voice", True):
            from .voice import synthesize
            lines=cfg.get("voice_lines",[scene[1] for scene in scenes])
            need(isinstance(lines,list) and len(lines)==len(scenes),"장면별 대본 수 확인")
            voice_path=root/"ko-f3.wav"
            synthesize(lines,seconds,voice_path)
            cmd += ["-i",str(voice_path),"-map","0:v","-map","1:a:0","-c:a","aac","-ar","48000","-b:a","128k"]
        if cfg.get("narration"):
            voice = str(folder/cfg["narration"])
            duration = float(subprocess.check_output(["ffprobe","-v","error","-show_entries","format=duration",
                "-of","csv=p=0",voice]))
            need(0 < duration <= seconds*len(scenes),"내레이션 길이 확인")
            cmd += ["-i",voice,"-map","0:v","-map","1:a:0","-c:a","aac"]
        subprocess.run(cmd+["-c:v","copy","-map_metadata","-1","-movflags","+faststart",str(target)],check=True)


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
