"""Device plumbing only. Brief capture stays in RAM; never counts as user turns."""
import json,time
import numpy as np
import sounddevice as sd
from engines import ROOT,Engines
from audio_loop import Audio,Cancelled

def main():
    e=Engines();pcm,tts=e.tts('Hello! A small green turtle is walking beside the lake today.')
    audio=Audio()
    report={'scope':'device opening/playback/cancel plumbing; no human ASR or human listening acceptance','raw_audio_saved':False,'real_user_turns':0}
    try:
        with sd.InputStream(samplerate=16000,channels=1,dtype='int16',blocksize=320) as s:
            chunks=[]
            for _ in range(25):
                block,overflow=s.read(320)
                if overflow:raise RuntimeError('input overflow')
                chunks.append(block)
        capture=np.concatenate(chunks)
        report['capture']={'frames':len(capture),'seconds':len(capture)/16000,'rms':float(np.sqrt(np.mean(capture.astype(np.float32)**2))),'device':sd.query_devices(sd.default.device[0])['name']}
        audio.play(pcm);report['new_nano_playback']={'completed':True,'seconds':len(pcm)/24000,'device':sd.query_devices(sd.default.device[1])['name'],**tts}
        class CancelSoon:
            def __init__(self):self.start=time.monotonic()
            def poll(self):
                if time.monotonic()-self.start>=.12:raise Cancelled()
        audio.keys=CancelSoon();cancelled=False
        try:audio.play(pcm)
        except Cancelled:cancelled=True
        report['playback_cancel']={'cancelled':cancelled,'playing_flag':audio.playing,'stream_active':bool(sd.get_stream().active)}
        assert cancelled and not audio.playing and not sd.get_stream().active
        audio.keys=CancelSoon();cancelled=False
        try:audio.capture(False)
        except Cancelled:cancelled=True
        report['capture_cancel']={'cancelled':cancelled,'recording_flag':audio.recording}
        assert cancelled and not audio.recording
    finally:audio.close();e.close()
    report['human_listening_quality']='pending'
    (ROOT/'reports/audio-device-probe.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
