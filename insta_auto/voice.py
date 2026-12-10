"""Offline Korean female variant. Uses only the supplied spoken text."""
import ctypes as c
import subprocess
import wave
import re


def synthesize(lines, seconds, output):
    import espeakng_loader as loader
    engine=c.CDLL(str(loader.get_library_path()))
    rate=engine.espeak_Initialize(2,0,str(loader.get_data_path()).encode(),0)
    if rate<=0 or engine.espeak_SetVoiceByName(b"ko+f3")!=0:
        raise ValueError("한국어 여성 합성음 초기화 실패")
    engine.espeak_SetParameter(1,165,0)
    data=bytearray()
    @c.CFUNCTYPE(c.c_int,c.POINTER(c.c_short),c.c_int,c.c_void_p)
    def collect(samples,count,events):
        if samples and count:
            data.extend(c.string_at(samples,2*count))
        return 0
    engine.espeak_SetSynthCallback(collect)
    with wave.open(str(output),"wb") as out:
        out.setparams((1,2,rate,0,"NONE","not compressed"))
        for index,text in enumerate(lines,1):
            data.clear()
            raw=re.sub(r"[^가-힣0-9a-zA-Z.,!?% ]"," ",text).strip().encode()
            if not raw or engine.espeak_Synth(raw,c.c_size_t(len(raw)+1),0,1,0,1,None,None) or not data:
                raise ValueError(f"{index}번 장면 음성 생성 실패")
            pace=max(1,len(data)/(2*rate*(seconds-.12)))
            if pace>1.32:
                raise ValueError(f"{index}번 장면의 내레이션을 줄여 주세요")
            pcm=subprocess.check_output(["ffmpeg","-v","error","-f","s16le","-ar",str(rate),
                "-ac","1","-i","pipe:0","-af",f"atempo={pace},apad,atrim=duration={seconds}",
                "-f","s16le","pipe:1"],input=data)
            if len(pcm)!=2*rate*seconds or not any(pcm):
                raise ValueError("음성 길이 또는 무음 확인 필요")
            out.writeframes(pcm)
