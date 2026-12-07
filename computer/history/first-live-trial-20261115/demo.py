"""Actual offline PC speech demo. No runtime downloads, services or fallback engines."""
import argparse,json,sys,time,traceback
from pathlib import Path
from engines import Engines,ROOT,read_wav,write_wav
from router import Router
from session import Session

def emit(event,**fields):
    record={'event':event,**fields};print(json.dumps(record,ensure_ascii=False),flush=True);return record
def main():
    p=argparse.ArgumentParser()
    p.add_argument('--devices',action='store_true');p.add_argument('--input-device',type=int);p.add_argument('--output-device',type=int)
    p.add_argument('--threshold',type=float,default=450,help='RMS threshold in signed16 sample units')
    p.add_argument('--wav',type=Path,help='Actual 16k mono WAV ASR, routing, and nano synthesis')
    p.add_argument('--say',help='Synthesize arbitrary new English text with actual nano')
    p.add_argument('--output',type=Path,default=ROOT/'output/latest.wav')
    p.add_argument('--play',action='store_true',help='Play the resulting 24kHz WAV')
    p.add_argument('--text',help='Text-only route test. This is not an ASR test.')
    p.add_argument('--log',type=Path,help='Opt in to locally saving live transcripts and decisions; audio is never saved')
    a=p.parse_args()
    if a.devices:
        import sounddevice as sd
        print(sd.query_devices());return
    router=Router()
    if a.text:emit('text_test',input=a.text,**router.route(a.text).dict());return
    e=Engines();lock=None
    try:
        if a.play or not (a.wav or a.say):
            from runtime_lock import DemoLock
            lock=DemoLock()
        if a.wav or a.say:
            if a.wav:
                text,stats=e.asr(read_wav(a.wav));emit('actual_wav_asr',transcript=text,**stats)
                decision=router.route(text);emit('decision',**decision.dict());text=decision.text
            else:text=a.say
            if text:
                pcm,stats=e.tts(text);write_wav(a.output,pcm);emit('actual_nano_tts',text=text,path=str(a.output.resolve()),**stats)
                if a.play:
                    from audio_loop import Audio
                    audio=Audio(a.input_device,a.output_device,a.threshold)
                    try:audio.play(pcm)
                    finally:audio.close()
            return
        from audio_loop import Audio,Cancelled,QuitRequested
        audio=Audio(a.input_device,a.output_device,a.threshold);session=Session();turns=0
        try:
            emit('ready',wake_phrase='Hello Buddy',endpoint_silence_s=1.2,max_utterance_s=8,idle_s=20,voice='en_us_e12nano',keys='Esc/Space cancel to standby; Q exit',record_audio=False)
            while True:
                try:
                    emit('listening',state='active' if session.active else 'standby')
                    reason,pcm=audio.capture(session.active)
                    if reason=='idle':session.idle();emit('idle_return');continue
                    if reason=='too_long':emit('clip_rejected',reason='8 second maximum reached; no partial transcript used');continue
                    if reason=='noise':emit('noise_ignored');continue
                    text,asr=audio.compute(e.asr,pcm);emit('actual_microphone_asr',transcript=text,**asr)
                    kind,question=session.accept_transcript(text)
                    if kind=='ignore':emit('standby_ignored');continue
                    if kind=='wake' and not question:
                        reply='Hello! I am listening.';decision={'decision':'wake','answer_id':'control.wake','text':reply,'action':'speak'}
                    else:
                        t=time.perf_counter();d=router.route(question);decision=d.dict();decision['retrieval_ms']=(time.perf_counter()-t)*1000
                        if d.action in ('stop','sleep'):session.idle();emit('decision',**decision);continue
                        if d.action=='none':continue
                        turns+=1;reply=d.text
                    emit('decision',**decision)
                    pcm,tts=audio.compute(e.tts,reply);emit('actual_nano_tts',**tts)
                    audio.play(pcm);record=emit('turn_played',origin='microphone',turn=turns,transcript=text,**decision,**asr,**tts)
                    if a.log:
                        a.log.parent.mkdir(parents=True,exist_ok=True)
                        with a.log.open('a',encoding='utf-8') as f:f.write(json.dumps(record,ensure_ascii=False)+'\n')
                except Cancelled:
                    session.cancel();emit('cancelled',remaining_audio=False,state='standby')
                except QuitRequested:emit('exited');break
        finally:audio.close()
    finally:
        e.close()
        if lock:lock.close()
if __name__=='__main__':
    try:main()
    except KeyboardInterrupt:print('Stopped.',flush=True)
    except Exception as exc:
        print(f'FAILED: {exc}',file=sys.stderr);sys.exit(1)
