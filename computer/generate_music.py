"""Two complete original instrumental scores, synthesized without sampled audio.

Each score has distinct sections, developing melodies, harmony, introduction and
coda. This is not a short recording repeated to fake a full track.
"""
from pathlib import Path
import hashlib,json,math,shutil,subprocess,wave
import numpy as np
ROOT=Path(__file__).resolve().parent
THEMES=[
 [0,2,4,7,9,7,4,2],[4,5,7,9,7,4,2,0],
 [7,9,11,12,11,9,7,4],[5,4,2,0,2,4,5,7],
 [9,7,5,4,2,4,7,9],[2,4,7,5,4,2,0,2],
 [12,11,9,7,5,7,9,4],[4,2,0,2,4,7,4,0]]
def note(midi):return 440*2**((midi-69)/12)
def main():
    tool=ROOT/'tools/audio/ffmpeg.exe';tool.parent.mkdir(parents=True,exist_ok=True)
    if not tool.exists():
        source=shutil.which('ffmpeg')
        if not source:raise RuntimeError('Provide a verified ffmpeg.exe for offline MP3 creation/decoding')
        shutil.copyfile(source,tool)
    directory=ROOT/'tf-card/common/music';directory.mkdir(parents=True,exist_ok=True)
    work=ROOT/'output/music-build';work.mkdir(parents=True,exist_ok=True);scores=[]
    for title,slug,bars,bpm,key,seed in [('Snowlight Parade','snowlight_parade',96,120,60,2026111501),('Pumpkin Garden Dance','pumpkin_garden',80,112,57,2026111502)]:
        rng=np.random.default_rng(seed);bar_samples=round(24000*240/bpm);beat=bar_samples/4
        path=work/(slug+'.wav');score=[]
        with wave.open(str(path),'wb') as wav:
            wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(24000)
            for bar in range(bars):
                section=bar//8;theme=THEMES[section%len(THEMES)];root=[0,5,9,7][(bar//2+section)%4]
                if section%3==1:theme=list(reversed(theme))
                octave=12 if section%4==2 else 0
                melody=[key+12+((n+(bar%2)*2)%13)+octave for n in theme]
                if bar<4:melody=melody[:4]+[None]*4
                if bar>=bars-4:melody=[key+12, None,key+16,None,key+19,None,key+12,None]
                sample=np.zeros(bar_samples,np.float64)
                for step,midi in enumerate(melody):
                    if midi is None:continue
                    start=round(step*beat/2);n=min(round(beat*.46),bar_samples-start);t=np.arange(n)/24000
                    env=np.minimum(1,t/.012)*np.exp(-t*5.0)
                    tone=np.sin(2*np.pi*note(midi)*t)+.22*np.sin(2*np.pi*note(midi)*2*t)
                    sample[start:start+n]+=.19*env*tone
                t=np.arange(bar_samples)/24000;envelope=np.minimum(1,t/.03)*np.minimum(1,(bar_samples/24000-t)/.06)
                for interval in [0,4 if root!=9 else 3,7]:sample+=.035*envelope*np.sin(2*np.pi*note(key+root+interval)*t)
                for beatno in range(4):
                    start=round(beatno*beat);n=min(round(.12*24000),bar_samples-start);tt=np.arange(n)/24000
                    sample[start:start+n]+=.09*np.sin(2*np.pi*(72*tt-90*tt*tt))*np.exp(-tt*30)
                    if beatno%2:sample[start:start+n]+=.025*rng.uniform(-1,1,n)*np.exp(-tt*50)
                if bar<2:sample*=.4+.3*bar
                if bar>=bars-2:sample*=max(.1,(bars-bar)/2)
                pcm=np.clip(sample*27000,-32768,32767).astype('<i2');wav.writeframes(pcm.tobytes())
                score.append({'bar':bar+1,'section':section+1,'root_midi':key+root,'melody_midi':melody})
        output=directory/(slug+'.mp3')
        subprocess.run([str(tool),'-v','error','-y','-i',str(path),'-codec:a','libmp3lame','-b:a','128k',str(output)],check=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        scores.append({'music_id':slug,'title':title,'duration_seconds_from_full_score':bars*bar_samples/24000,'bars':bars,'bpm':bpm,'score':score,'file':output.relative_to(ROOT/'tf-card').as_posix(),'sha256':hashlib.sha256(output.read_bytes()).hexdigest(),'source':'Original procedural instrumental composition created for this project by Codex,2026-11-15','rights':'No third-party samples or melodies intentionally used; machine-assisted generation, no claim of exclusivity or external licensing clearance','complete_track':True,'short_recording_looped':False})
    (ROOT/'tf-card/common/music/SCORES_AND_SOURCES.json').write_text(json.dumps(scores,indent=2)+'\n')
    (ROOT/'reports/music-build.json').write_text(json.dumps({'tracks':[{k:v for k,v in s.items() if k!='score'} for s in scores],'encoder':str(tool),'encoder_sha256':hashlib.sha256(tool.read_bytes()).hexdigest(),'human_listening':'pending'},indent=2)+'\n')
    print([(s['title'],s['duration_seconds_from_full_score']) for s in scores])
if __name__=='__main__':main()
