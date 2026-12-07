"""Single owner for commands/ASR; independent bounded producer/output consumer."""
import json,queue,threading,time
from pathlib import Path
from engines import Engines,ROOT
from holiday_controls import Controller
from holiday_dialogue import HolidayDialogue,request_frame
from router import normalize
import hotword_spot
from holiday_audio import DeviceSink,Microphone
from bargein import BargeInMonitor,command_from_text,acoustic_continue_evidence,acoustic_continue_blocked
from speech_pipeline import SpeechPipeline,ResumeStorySegments
from asr_diagnostics import LocalASRSamples,summarize_pcm
class HolidayRuntime:
    def __init__(self,emit,holiday='christmas',input_device=None,output_device=None,threshold=450,card_root=None,asr_capture_dir=None,bargein_threshold=None,bargein_preroll_ms=240):
        self.card_root=Path(card_root).resolve() if card_root else ROOT/'tf-card'
        self.emit=emit;self.state_lock=threading.RLock();self.controller=Controller();self.dialogue=HolidayDialogue(self.card_root,holiday=holiday);self.selected_holiday=self.dialogue.active_card;self.asr_samples=LocalASRSamples(asr_capture_dir);self.input_device=input_device;self.threshold=threshold;self.bargein_threshold=threshold if bargein_threshold is None else bargein_threshold;self.bargein_preroll_ms=bargein_preroll_ms
        prompt_path=self.card_root/'common/system/talk_prompts.json'
        if not prompt_path.is_file():raise RuntimeError('Talk prompt data missing; use the EN-HOLIDAY-002 card pack')
        prompt_data=json.loads(prompt_path.read_text(encoding='utf8'))
        if prompt_data.get('voice_id')!='en_us_e12nano':raise RuntimeError('Talk prompt voice mismatch')
        self.talk_prompts=prompt_data['prompts'];self.engine=Engines() if self.dialogue.engine_profile=='legacy' else Engines(profile=self.dialogue.engine_profile)
        self.sink=DeviceSink(output_device,emit);self.microphone=Microphone(input_device,threshold)
        level_path=self.card_root/'common/system/output_levels.json'
        if level_path.is_file():
            if 'common/system/output_levels.json' not in self.dialogue.cards[self.selected_holiday]['files']:raise RuntimeError('Output profile missing from card manifest')
            levels=json.loads(level_path.read_text(encoding='utf8'))
            self.sink.configure_levels(levels)
        self.pipeline=SpeechPipeline(self.engine,self.sink,emit);self.pipeline.record_limit=16;self.commands=queue.Queue();self.mic_cancel=threading.Event();self.mic_submit=threading.Event();self.closed=False;self.bargein=None;self.active_play=None;self.paused_bookmark=None
        self.music=json.loads((self.card_root/'common/music/SCORES_AND_SOURCES.json').read_text());self.controller.music_count=len(self.music);self.story_cursor=-1;self.worker=threading.Thread(target=self._work,daemon=True,name='single-audio-owner');self.worker.start()
        self.emit('ready',contract=self.dialogue.cards[self.selected_holiday].get('content_version','EN-HOLIDAY-002'),wake_required=False,selected_card=self.selected_holiday,card_root=str(self.card_root),card_usage=self.dialogue.cards[self.selected_holiday].get('usage','engineering_fixture'),buttons='Music short=start/next,long=stop;Talk long=on/off;Talk short=stop any activity,say I am listening and open talk in one press',pcm_pool_bytes=786432,raw_recording_saved=False,ASR_recording_opt_in=self.asr_samples.directory is not None,ASR_sample_directory=str(self.asr_samples.directory) if self.asr_samples.directory else None,bargein_threshold=self.bargein_threshold,bargein_preroll_ms=self.bargein_preroll_ms)
    def handle(self,event):
        if event=='CatalogNextStory':
            with self.state_lock:
                next_index=(self.story_cursor+1)%len(self.dialogue.catalog)
                return self._catalog_story(self.dialogue.catalog[next_index]['story_id'])
        if isinstance(event,str) and event.startswith('CatalogStory:'):
            return self._catalog_story(event[len('CatalogStory:'):])
        if isinstance(event,str) and event.startswith('CatalogMusic:'):
            return self._catalog_music(event[len('CatalogMusic:'):])
        with self.state_lock:
            effects=self.controller.handle(event)
            if effects and event=='TalkLong':self.controller.mode='opening' if self.controller.talk else 'closing'
            elif effects and event=='Goodbye':self.controller.mode='closing'
            state=self.controller.snapshot()
        self.emit('button_event',event_name=event,effects=effects,state=state)
        if not effects:return
        if effects==['submit_recording']:self.mic_submit.set();return
        if event in ('Goodbye','MusicShort','MusicLong','TalkLong'):
            with self.state_lock:self.active_play=None;self.paused_bookmark=None
        self._stop_bargein()
        self.mic_cancel.set();self.pipeline.cancel();self.sink.flush();self.mic_submit.clear()
        generation=state['generation']
        intent='interrupt' if state['mode']=='interrupted' else 'open_talk' if state['mode']=='opening' else 'close_talk' if state['mode']=='closing' else 'music' if state['mode']=='music' else 'listen' if state['talk'] else 'idle'
        reset=event in ('TalkLong','MusicShort','Goodbye') or (event=='TalkShort' and state['mode'] in ('opening','interrupted'))
        self.commands.put((generation,intent,reset))
    def _catalog_music(self,music_id,input_source='catalog_button',expected_generation=None):
        matching=[i for i,track in enumerate(self.music) if track.get('music_id')==music_id]
        if len(matching)!=1:raise ValueError('Unknown or duplicate catalog music id')
        with self.state_lock:
            if self.closed:return
            if expected_generation is not None and not self._valid(expected_generation):return
            self.active_play=None;self.paused_bookmark=None
            self.controller.generation+=1;self.controller.talk=False;self.controller.mode='music';self.controller.track=matching[0];self.controller.context.clear();g=self.controller.generation
        self._stop_bargein()
        self.mic_cancel.set();self.pipeline.cancel();self.sink.flush();self.mic_submit.clear()
        self.emit('catalog_music_requested',music_id=music_id,title=self.music[matching[0]]['title'],generation=g,input_source=input_source,ASR_tested=input_source=='asr_final')
        self.commands.put((g,'music',True))
    def _catalog_story(self,story_id):
        if story_id not in {x['story_id'] for x in self.dialogue.catalog}:raise ValueError('Unknown catalog story id')
        with self.state_lock:
            if self.closed:return
            self.active_play=None;self.paused_bookmark=None
            notice=not self.controller.talk;self.controller.generation+=1;self.controller.talk=True;self.controller.mode='opening' if notice else 'speaking';self.controller.context.clear();g=self.controller.generation
            self.story_cursor=next(i for i,x in enumerate(self.dialogue.catalog) if x['story_id']==story_id)
        self._stop_bargein()
        self.mic_cancel.set();self.pipeline.cancel();self.sink.flush();self.mic_submit.clear()
        self.emit('catalog_story_requested',story_id=story_id,generation=g,input_source='catalog_button',ASR_tested=False)
        self.commands.put((g,'catalog_story',{'story_id':story_id,'open_notice':notice}))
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
    def _interrupt_notice(self,g):
        text='I am listening.'
        with self.state_lock:
            if not self._valid(g):return False
            self.controller.mode='interrupting'
            self.emit('interrupt_notice_started',generation=g,text=text,voice='en_us_e12nano',microphone_open=False)
            self.pipeline.start(self.dialogue._speech_segments(text),g)
        self._wait_pipeline(g)
        completed=self._valid(g)
        if completed:
            with self.state_lock:
                if self._valid(g):self.controller.mode='interrupted'
        self.emit('interrupt_notice_finished' if completed else 'interrupt_notice_cancelled',generation=g,text=text)
        return completed
    def _goodnight_notice(self,g):
        text='Good night! Sleep well.'
        with self.state_lock:
            if not self._valid(g):return False
            self.controller.mode='closing'
            self.emit('goodnight_notice_started',generation=g,text=text,voice='en_us_e12nano',microphone_open=False)
            self.pipeline.start(self.dialogue._speech_segments(text),g)
        self._wait_pipeline(g)
        completed=self._valid(g)
        if completed:
            with self.state_lock:
                if self._valid(g):
                    self.controller.talk=False;self.controller.mode='idle';self.controller.context.clear()
        self.emit('goodnight_notice_finished' if completed else 'goodnight_notice_cancelled',generation=g,text=text)
        return completed
    def _start_bargein(self,g):
        self._stop_bargein()
        monitor=BargeInMonitor(self.sink,self.engine,lambda command,text:self._voice_command(g,command,text),self.emit,threshold=self.bargein_threshold,device=self.input_device,generation=g,asr_samples=self.asr_samples,pre_roll_ms=self.bargein_preroll_ms)
        self.bargein=monitor;monitor.start()
    def _stop_bargein(self,monitor=None):
        current=self.bargein
        if monitor is None:monitor=current
        if current is monitor:self.bargein=None
        if monitor is not None:monitor.stop()
    def _voice_command(self,g,command,text):
        if command=='Stop':
            bookmark=None
            with self.state_lock:
                if not self._valid(g):return
                mode=self.controller.mode
                if mode not in ('speaking','music') or not self.pipeline.is_alive() or self.active_play is None:
                    reason='no_active_playback';action=None
                else:
                    position=self.pipeline.bookmark()
                    if position is None:
                        reason='no_playback_position';action=None
                    else:
                        # Freeze a logical position, then tear down the current
                        # buffer.  A normal dialogue answer may reuse the shared
                        # sink; Continue later seeks/re-synthesizes from this
                        # bookmark rather than depending on that buffer.
                        self.paused_bookmark={'play':dict(self.active_play),'position':dict(position)}
                        bookmark={'kind':self.active_play['kind'],'segment':position['segment'],'offset_samples':position['offset_samples']}
                        self.controller.mode='paused';self.controller.talk=True
                        self.pipeline.cancel();self.sink.flush();action='paused_with_bookmark';reason=None
            if action:
                self._stop_bargein()
                self.emit('voice_command',generation=g,command=command,text=text,mode=mode,effect=action,bookmark=bookmark)
            else:
                self.emit('voice_command_ignored',generation=g,command=command,text=text,mode=mode,reason=reason)
            return
        if command=='Continue':
            with self.state_lock:
                if not self._valid(g):return
                mode=self.controller.mode
                if not self.sink.paused.is_set():
                    reason='not_paused';action=None
                else:
                    self.sink.resume();action='resumed_current_pcm';reason=None
            if action:
                self.emit('voice_command',generation=g,command=command,text=text,mode=mode,effect=action)
            else:
                self.emit('voice_command_ignored',generation=g,command=command,text=text,mode=mode,reason=reason)
            return
        if command=='Goodbye':
            self._voice_close(g,text)
    def _voice_close(self,g,text):
        with self.state_lock:
            if not self._valid(g):return
            self.controller.generation+=1;self.controller.talk=False;self.controller.mode='idle';self.controller.context.clear();self.active_play=None;self.paused_bookmark=None;new_g=self.controller.generation
            # Cancel the shared audio owner under the same lock, so a concurrent
            # new track cannot be torn down by the previous generation's close.
            self.mic_cancel.set();self.pipeline.cancel();self.sink.flush();self.mic_submit.clear()
            self.dialogue.clear()
            old_monitor=self.bargein;self.bargein=None
        self._stop_bargein(old_monitor)
        self.emit('voice_closed',generation=new_g,from_generation=g,text=text,all_channels_closed=True,spoken_goodbye=False)
    def _play_music(self,g,start_track=None,start_sample=0):
        if not self.music:return
        index=self.controller.track if start_track is None else int(start_track)
        first=True
        self._start_bargein(g)
        try:
            while self._valid(g) and self.controller.mode=='music':
                track=self.music[index]
                self.active_play={'kind':'music','track':index,'file':track['file'],'title':track['title']}
                self.emit('music_started',generation=g,title=track['title'],resumed=bool(first and start_sample))
                with self.state_lock:
                    if not self._valid(g):break
                    self.controller.track=index
                    self.pipeline.start([],g,music=self.card_root/track['file'],music_start_sample=start_sample if first else 0)
                first=False
                self._wait_pipeline(g,drain=False)
                with self.state_lock:
                    if self._valid(g) and self.controller.mode=='music':index=(index+1)%len(self.music)
        finally:self._stop_bargein()
    def _resume_playback(self,g):
        with self.state_lock:
            if not self._valid(g) or self.paused_bookmark is None:return False
            saved=self.paused_bookmark;self.paused_bookmark=None
            play=dict(saved['play']);position=saved['position'];kind=play.get('kind')
            if kind not in ('story','music'):return False
            self.active_play=play
            self.controller.mode='speaking' if kind=='story' else 'music'
            if kind=='story':self.controller.talk=True
        if kind=='story':
            segments=ResumeStorySegments(play['segments'],position.get('segment',0),position.get('offset_samples',0))
            with self.state_lock:
                if not self._valid(g):return False
                self.pipeline.start(segments,g)
            self.emit('playback_resumed',generation=g,kind='story',story_id=play.get('story_id'),segment=position.get('segment',0),offset_samples=position.get('offset_samples',0))
            self._start_bargein(g)
            try:self._wait_pipeline(g)
            finally:self._stop_bargein()
            with self.state_lock:
                if not self._valid(g):return True
                paused=self.controller.mode=='paused'
            if not paused:
                self.emit('catalog_story_finished',story_id=play.get('story_id'),generation=g,resumed=True)
                with self.state_lock:
                    if not self._valid(g):return True
                    self.active_play=None
            with self.state_lock:
                if not self._valid(g):return True
                self.controller.talk=True;self.mic_cancel.clear()
            self.dialogue.last_time=time.monotonic();self._listen(g)
            return True
        self._play_music(g,play.get('track'),int(position.get('sample_offset',0) or 0))
        if self._valid(g) and self.controller.talk:
            self.mic_cancel.clear();self.dialogue.last_time=time.monotonic();self._listen(g)
        return True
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
                if intent=='catalog_story':
                    if reset_context['open_notice'] and not self._talk_notice(g,'open'):continue
                    item=next(x for x in self.dialogue.catalog if x['story_id']==reset_context['story_id'])
                    decision=self.dialogue._story(item,True)
                    with self.state_lock:
                        if not self._valid(g):continue
                        self.controller.mode='speaking';self.controller.context=dict(decision['state'])
                        self.active_play={'kind':'story','story_id':item['story_id'],'title':item['title'],'segments':decision['segments']}
                        self.paused_bookmark=None;self.pipeline.start(decision['segments'],g)
                    self.emit('catalog_story_started',story_id=item['story_id'],title=item['title'],generation=g,input_source='catalog_button',ASR_tested=False)
                    self._start_bargein(g)
                    try:self._wait_pipeline(g)
                    finally:self._stop_bargein()
                    if self._valid(g):
                        if self.controller.mode!='paused':
                            self.emit('catalog_story_finished',story_id=item['story_id'],generation=g)
                            with self.state_lock:
                                if not self._valid(g):continue
                                self.active_play=None;self.mic_cancel.clear()
                            self.dialogue.last_time=time.monotonic()
                        else:self.mic_cancel.clear()
                        self._listen(g)
                elif intent=='music':
                    self._play_music(g)
                    if self._valid(g) and self.controller.talk:
                        self.mic_cancel.clear();self.dialogue.last_time=time.monotonic();self._listen(g)
                elif intent=='interrupt':
                    if self._interrupt_notice(g) and self.controller.talk:
                        with self.state_lock:
                            if not self._valid(g):continue
                            self.mic_cancel.clear()
                        self.dialogue.last_time=time.monotonic()
                        self._listen(g)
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
    def _acoustic_continue(self,g,text,decision):
        if self.paused_bookmark is None or decision.get('decision')!='fallback.unclear':return False
        if acoustic_continue_blocked(text):
            self.emit('acoustic_continue_blocked',generation=g,transcript=text,reason='ordinary_word_guard')
            return False
        evidence=acoustic_continue_evidence(self.engine)
        if not evidence:return False
        self.emit('acoustic_continue_rescue',generation=g,transcript=text,original_decision=decision.get('decision'),**evidence)
        return self._resume_playback(g)

    def _listen(self,g):
        self._stop_bargein();self.sink.paused.clear()
        while self._valid(g) and self.controller.talk:
            if not self._mode(g,'listening'):return
            self.emit('listening',generation=g,state=self.controller.snapshot())
            reason,pcm=self.microphone.capture(self.mic_cancel,self.mic_submit,self.emit)
            self.emit('recording_finished',generation=g,reason=reason,samples=0 if pcm is None else len(pcm))
            if not self._valid(g) or reason=='cancelled':return
            if reason=='idle':
                if self.dialogue.retry_context_active():
                    self.emit('context_kept_for_asr_retry',generation=g,state=dict(self.dialogue.state),retry_until=self.dialogue.context_retry_deadline)
                    continue
                self.dialogue.clear()
                with self.state_lock:
                    if self._valid(g):self.controller.silence_timeout()
                continue
            if pcm is None:continue
            if not self._mode(g,'processing'):return
            self.emit('asr_input_quality',generation=g,**summarize_pcm(pcm))
            text,stats=self.engine.asr(pcm)
            self.emit('actual_microphone_asr',generation=g,transcript=text,**stats)
            if not self._valid(g):self.emit('stale_asr_discarded',generation=g);return
            if self.asr_samples.directory is not None:
                try:
                    saved=self.asr_samples.save(pcm,text,g,stats)
                    self.emit('asr_diagnostic_sample_saved',generation=g,path=saved,raw_transcript_unchanged=True,local_only=True)
                except Exception as exc:self.emit('asr_diagnostic_save_failed',generation=g,message=str(exc),normal_dialogue_continues=True)
            if self.paused_bookmark is not None:
                command=command_from_text(text)
                if command=='Continue':
                    if self._resume_playback(g):return
                if command=='Goodbye':self._voice_close(g,text);return
            decision=self.dialogue.route(text,input_mode='asr_final')
            spoken=normalize(text)
            decision=hotword_spot.rescue(self.dialogue,decision,spoken,request_frame(spoken)[0],self.engine.score_phrase,stats.get('output_frames'))
            with self.state_lock:
                if not self._valid(g):return
                self.controller.context=dict(decision['state'])
                if decision['action']=='story':
                    self.story_cursor=next(i for i,x in enumerate(self.dialogue.catalog) if x['story_id']==decision['story_id'])
                    self.paused_bookmark=None
            self.emit('decision',generation=g,transcript=text,**{k:v for k,v in decision.items() if k!='segments'})
            # EN-A1-034: only a paused story/music bookmark can turn an otherwise
            # unresolved short utterance into Continue.  Normal questions have
            # already routed above, so this cannot hijack a spoken answer.
            if self._acoustic_continue(g,text,decision):return
            # EN-A1-035: a damaged ordinary question may still be recovered by
            # scoring a small, lexically related set of library key phrases.
            if decision.get('decision') in ('fallback.unclear','fallback.knowledge'):
                rescued=self.dialogue.acoustic_answer(self.engine,text)
                if rescued:
                    evidence=rescued.pop('acoustic_intent_rescue',{})
                    with self.state_lock:
                        if not self._valid(g):return
                        self.controller.context=dict(rescued['state'])
                    self.emit('acoustic_intent_rescue',generation=g,transcript=text,original_decision=decision.get('decision'),decision=rescued['decision'],**evidence)
                    decision=rescued
            if decision['action']=='music':
                self._catalog_music(decision['music_id'],input_source='asr_final',expected_generation=g);return
            if decision['action'] in ('stop','goodbye'):
                if decision['action']=='goodbye':
                    if decision.get('goodnight'):
                        self._goodnight_notice(g);return
                    self.handle('Goodbye');return
                self.dialogue.clear();continue
            if not decision['segments']:continue
            with self.state_lock:
                if not self._valid(g):return
                self.controller.mode='speaking'
                if decision['action']=='story':
                    self.active_play={'kind':'story','story_id':decision.get('story_id'),'title':decision.get('text',''),'segments':decision['segments']}
                else:self.active_play=None
                self.pipeline.start(decision['segments'],g)
            monitor_playback=decision['action']=='story'
            if monitor_playback:self._start_bargein(g)
            try:self._wait_pipeline(g)
            finally:
                if monitor_playback:self._stop_bargein()
            if self._valid(g) and not decision.get('context_preserved'):
                self.dialogue.last_time=time.monotonic()
            with self.state_lock:
                if self._valid(g) and decision['action']=='story' and self.controller.mode!='paused':self.active_play=None
    def close(self):
        self._stop_bargein()
        with self.state_lock:self.closed=True;self.controller.generation+=1
        self.mic_cancel.set();self.pipeline.cancel();self.sink.flush()
        self.worker.join(10)
        if self.worker.is_alive():raise RuntimeError('Worker still owns compute; refusing premature release')
        self.pipeline.join(10);self.sink.close();self.engine.close();self.emit('closed',audio_released=True)