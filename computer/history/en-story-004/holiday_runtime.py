"""Single owner for commands/ASR; independent bounded producer/output consumer."""
import json,queue,threading,time
from pathlib import Path
from engines import Engines,ROOT
from holiday_controls import Controller
from holiday_dialogue import HolidayDialogue
from holiday_audio import DeviceSink,Microphone
from speech_pipeline import SpeechPipeline
class HolidayRuntime:
    def __init__(self,emit,holiday='christmas',input_device=None,output_device=None,threshold=450,card_root=None):
        self.card_root=Path(card_root).resolve() if card_root else ROOT/'tf-card'
        self.emit=emit;self.state_lock=threading.RLock();self.controller=Controller();self.dialogue=HolidayDialogue(self.card_root,holiday=holiday)
        prompt_path=self.card_root/'common/system/talk_prompts.json'
        if not prompt_path.is_file():raise RuntimeError('Talk prompt data missing; use the EN-HOLIDAY-002 card pack')
        prompt_data=json.loads(prompt_path.read_text(encoding='utf8'))
        if prompt_data.get('voice_id')!='en_us_e12nano':raise RuntimeError('Talk prompt voice mismatch')
        self.talk_prompts=prompt_data['prompts'];self.engine=Engines()
        self.sink=DeviceSink(output_device,emit);self.microphone=Microphone(input_device,threshold)
        self.pipeline=SpeechPipeline(self.engine,self.sink,emit);self.commands=queue.Queue();self.mic_cancel=threading.Event();self.mic_submit=threading.Event();self.closed=False
        self.music=json.loads((self.card_root/'common/music/SCORES_AND_SOURCES.json').read_text());self.controller.music_count=len(self.music);self.worker=threading.Thread(target=self._work,daemon=True,name='single-audio-owner');self.worker.start()
        self.emit('ready',contract='EN-HOLIDAY-002',wake_required=False,selected_card=holiday,card_root=str(self.card_root),card_usage=self.dialogue.cards[holiday].get('usage','engineering_fixture'),buttons='Music short=start/next,long=stop;Talk long=on/off with voice notices,short=interrupt/submit',pcm_pool_bytes=786432,raw_recording_saved=False)
    def handle(self,event):
        with self.state_lock:
            effects=self.controller.handle(event)
            if effects and event=='TalkLong':self.controller.mode='opening' if self.controller.talk else 'closing'
            elif effects and event=='Goodbye':self.controller.mode='closing'
            state=self.controller.snapshot()
        self.emit('button_event',event_name=event,effects=effects,state=state)
        if not effects:return
        if effects==['submit_recording']:self.mic_submit.set();return
        self.mic_cancel.set();self.pipeline.cancel();self.sink.flush();self.mic_submit.clear()
        generation=state['generation']
        intent='open_talk' if state['mode']=='opening' else 'close_talk' if state['mode']=='closing' else 'music' if state['mode']=='music' else 'listen' if state['talk'] else 'idle'
        self.commands.put((generation,intent,event in ('TalkLong','MusicShort','Goodbye')))
    def _valid(self,g):return not self.closed and self.controller.accept(g)
    def _mode(self,g,mode):
        with self.state_lock:
            if not self._valid(g):return False
            self.controller.mode=mode;return True
    def _wait_pipeline(self,g,drain=True):
        while self.pipeline.is_alive():
            if not self._valid(g):self.pipeline.cancel()
            self.pipeline.join(.05)
        if self.pipeline.error:raise self.pipeline.error
        if drain and self._valid(g):self.sink.drain_and_pause(self.pipeline.cancel_token)
    def _talk_notice(self,g,role):
        prompt=self.talk_prompts[role]
        with self.state_lock:
            if not self._valid(g):return False
            self.controller.mode='opening' if role=='open' else 'closing'
            self.emit('talk_notice_started',generation=g,role=role,text=prompt['text'],voice='en_us_e12nano',microphone_open=False)
            self.pipeline.start(prompt['segments'],g)
        self._wait_pipeline(g)
        completed=self._valid(g)
        self.emit('talk_notice_finished' if completed else 'talk_notice_cancelled',generation=g,role=role,text=prompt['text'])
        return completed
    def _work(self):
        while not self.closed:
            try:g,intent,reset_context=self.commands.get(timeout=.1)
            except queue.Empty:continue
            if not self._valid(g):continue
            try:
                self.pipeline.cancel()
                if not self.pipeline.join(10):raise RuntimeError('Native producer did not release resources; no new owner started')
                if not self._valid(g):continue
                if reset_context:self.dialogue.clear()
                if intent=='music':
                    while self._valid(g) and self.controller.mode=='music':
                        track=self.music[self.controller.track];self.emit('music_started',generation=g,title=track['title'])
                        with self.state_lock:
                            if not self._valid(g):break
                            self.pipeline.start([],g,music=self.card_root/track['file'])
                        self._wait_pipeline(g,drain=False)
                        with self.state_lock:
                            if self._valid(g):self.controller.track=(self.controller.track+1)%len(self.music)
                elif intent=='close_talk':
                    if self._talk_notice(g,'close'):self._mode(g,'idle')
                elif intent in ('open_talk','listen'):
                    if intent=='open_talk' and not self._talk_notice(g,'open'):continue
                    with self.state_lock:
                        if not self._valid(g):continue
                        self.mic_cancel.clear()
                    if not reset_context:self.dialogue.last_time=time.monotonic()
                    self._listen(g)
            except Exception as exc:
                self.emit('error',generation=g,message=str(exc),mode=self.controller.mode)
                with self.state_lock:
                    if self._valid(g):self.sink.flush();self.mic_cancel.set();self.controller.mode='error' if self.controller.talk else 'idle'
                if self._valid(g):
                    instruction='Short Talk press retries;long Talk press closes. No automatic device retry.' if self.controller.talk else 'Talk is off;long Talk press opens it again. Voice notice failed.'
                    self.emit('retry_required',generation=g,instruction=instruction)
    def _listen(self,g):
        while self._valid(g) and self.controller.talk:
            if not self._mode(g,'listening'):return
            self.emit('listening',generation=g,state=self.controller.snapshot())
            reason,pcm=self.microphone.capture(self.mic_cancel,self.mic_submit,self.emit)
            self.emit('recording_finished',generation=g,reason=reason,samples=0 if pcm is None else len(pcm))
            if not self._valid(g) or reason=='cancelled':return
            if reason=='idle':
                self.dialogue.clear()
                with self.state_lock:
                    if self._valid(g):self.controller.silence_timeout()
                continue
            if pcm is None:continue
            if not self._mode(g,'processing'):return
            text,stats=self.engine.asr(pcm)
            self.emit('actual_microphone_asr',generation=g,transcript=text,**stats)
            if not self._valid(g):self.emit('stale_asr_discarded',generation=g);return
            decision=self.dialogue.route(text)
            with self.state_lock:
                if not self._valid(g):return
                self.controller.context=dict(decision['state'])
            self.emit('decision',generation=g,transcript=text,**{k:v for k,v in decision.items() if k!='segments'})
            if decision['action'] in ('stop','goodbye'):
                if decision['action']=='goodbye':self.handle('Goodbye');return
                self.dialogue.clear();continue
            if not decision['segments']:continue
            with self.state_lock:
                if not self._valid(g):return
                self.controller.mode='speaking';self.pipeline.start(decision['segments'],g)
            self._wait_pipeline(g)
            if self._valid(g):self.dialogue.last_time=time.monotonic()
    def close(self):
        with self.state_lock:self.closed=True;self.controller.generation+=1
        self.mic_cancel.set();self.pipeline.cancel();self.sink.flush()
        self.worker.join(10)
        if self.worker.is_alive():raise RuntimeError('Worker still owns compute; refusing premature release')
        self.pipeline.join(10);self.sink.close();self.engine.close();self.emit('closed',audio_released=True)
