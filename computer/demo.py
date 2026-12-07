"""Actual offline PC speech demo. No runtime downloads, services or fallback engines."""
import argparse,json,sys,time,traceback
from pathlib import Path
from engines import Engines,ROOT,read_wav,write_wav
from router import Router
from session import Session
from event_log import EventLog
from wake_gate import WakeGate

LOGGER=EventLog()
def emit(event,**fields):
    return LOGGER.emit(event,**fields)
def main():
    global LOGGER
    p=argparse.ArgumentParser()
    p.add_argument('--devices',action='store_true');p.add_argument('--input-device',type=int);p.add_argument('--output-device',type=int)
    p.add_argument('--threshold',type=float,default=450,help='RMS threshold in signed16 sample units')
    p.add_argument('--wav',type=Path,help='Actual 16k mono WAV ASR, routing, and nano synthesis')
    p.add_argument('--say',help='Synthesize arbitrary new English text with actual nano')
    p.add_argument('--output',type=Path,default=ROOT/'output/latest.wav')
    p.add_argument('--play',action='store_true',help='Play the resulting 24kHz WAV')
    p.add_argument('--text',help='Text-only route test. This is not an ASR test.')
    p.add_argument('--log',type=Path,help='Opt in to append-only local event/transcript/decision diagnostics; raw audio is never saved')
    a=p.parse_args()
    LOGGER=EventLog(a.log,source_mode='text_test' if a.text else 'prerecorded_wav' if a.wav else 'new_text_synthesis' if a.say else 'microphone')
    if a.log:emit('log_started',path=str(a.log.resolve()),append_only=True,record_audio=False)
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
        from audio_loop import Audio,Cancelled,QuitRequested,ManualActivation
        gate=WakeGate();audio=Audio(a.input_device,a.output_device,a.threshold);session=Session();turns=0
        try:
            emit('ready',wake_phrase='Hello Buddy',wake_mode='native_CTC_experimental_hold',wake_threshold=gate.threshold,wake_quality_status=gate.config['quality_status'],manual_activation='Enter: manual_diagnostic_active; does not count as voice wake',user_instruction='语音唤醒仍在校准（HOLD）。按 Enter 进入手动诊断，再说英文问题；手动开门不算语音唤醒通过。',endpoint_silence_s=1.2,max_utterance_s=8,idle_s=20,voice='en_us_e12nano',devices=audio.device_info,keys='Enter manual diagnostic; Esc/Space cancel to standby; Q exit',record_audio=False)
            while True:
                stage='capture'
                try:
                    emit('listening',state='manual_diagnostic_active' if session.activation_source=='manual_diagnostic' else 'active' if session.active else 'standby',activation_source=session.activation_source)
                    progress=(lambda **metrics:emit('capture_progress',**metrics)) if a.log else None
                    reason,pcm=audio.capture(session.active,on_progress=progress)
                    emit('capture_completed',reason=reason,samples=0 if pcm is None else len(pcm),metrics=audio.last_capture,record_audio=False)
                    if reason=='idle':session.idle();emit('idle_return');continue
                    if reason=='too_long':emit('clip_rejected',reason='8 second maximum reached; no partial transcript used');continue
                    if reason=='noise':emit('noise_ignored');continue
                    stage='asr';emit('asr_started',samples=len(pcm))
                    text,asr=audio.compute(e.asr,pcm);emit('actual_microphone_asr',origin='microphone',transcript=text,**asr)
                    wake=gate.evaluate(asr);emit('wake_evaluation',actual_greedy=text,**wake)
                    stage='wake_and_routing';active_before=session.active
                    kind,question=session.accept_transcript(text,wake_passed=wake['passed'])
                    emit('transcript_state',transcript=text,active_before=active_before,active_after=session.active,activation_source=session.activation_source,kind=kind,question=question)
                    if kind=='ignore':emit('standby_ignored',reason='native_CTC_wake_gate_not_passed',transcript=text,wake_score=wake['wake_score'],threshold=wake['threshold'],hint='Enter enables manual_diagnostic_active; voice wake quality is on hold');continue
                    if kind=='wake' and not question:
                        reply='Hello! I am listening.';decision={'decision':'wake','answer_id':'control.wake','text':reply,'action':'speak'}
                    else:
                        t=time.perf_counter();d=router.route(question);decision=d.dict();decision['retrieval_ms']=(time.perf_counter()-t)*1000
                        if d.action in ('stop','sleep'):session.idle();emit('decision',**decision);continue
                        if d.action=='none':emit('decision',**decision);continue
                        turns+=1;reply=d.text
                    emit('decision',**decision)
                    stage='tts';emit('tts_started',text=reply,answer_id=decision['answer_id'])
                    pcm,tts=audio.compute(e.tts,reply);emit('actual_nano_tts',**tts)
                    stage='playback';emit('playback_started',samples=len(pcm),sample_rate=24000,duration_s=len(pcm)/24000)
                    audio.play(pcm);emit('turn_played',origin='microphone',turn=turns,transcript=text,activation_source=session.activation_source,voice_wake_quality_accepted=False,**decision,**asr,**tts)
                except ManualActivation:
                    session.activate_manual();emit('manual_diagnostic_active',trigger='keyboard_Enter',stage=stage,active=True,activation_source=session.activation_source,counts_as_voice_wake=False,capture_metrics=audio.last_capture if stage=='capture' else None)
                except Cancelled:
                    session.cancel();emit('cancelled',stage=stage,remaining_audio=False,state='standby',capture_metrics=audio.last_capture if stage=='capture' else None)
                except QuitRequested:emit('exited',stage=stage,capture_metrics=audio.last_capture if stage=='capture' else None);break
                except Exception as exc:
                    emit('pipeline_error',stage=stage,error_type=type(exc).__name__,message=str(exc),capture_metrics=audio.last_capture if stage=='capture' else None)
                    raise
        finally:audio.close();emit('audio_released',recording=False,playing=False)
    finally:
        e.close()
        if lock:lock.close()
if __name__=='__main__':
    try:main()
    except KeyboardInterrupt:emit('cancelled',reason='keyboard_interrupt',remaining_audio=False,state='exited')
    except Exception as exc:
        emit('error',error_type=type(exc).__name__,message=str(exc),fatal=True)
        print(f'FAILED: {exc}',file=sys.stderr);sys.exit(1)
