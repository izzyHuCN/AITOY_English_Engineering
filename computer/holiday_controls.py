"""Shared physical/Tk button events and pure audio ownership state machine."""
from dataclasses import dataclass,field
from button_settings import LONG_PRESS_MS,DEBOUNCE_MS
@dataclass
class _Button:
    down:bool=False
    since:int=0
    last_edge:int=-100000
    long_sent:bool=False
class ButtonDebouncer:
    def __init__(self,long_press_ms=LONG_PRESS_MS):
        if type(long_press_ms) is not int or not DEBOUNCE_MS<long_press_ms<=5000:raise ValueError('Invalid long press threshold')
        self.long_press_ms=long_press_ms;self.buttons={name:_Button() for name in ('Music','Talk')}
    def press(self,button,now_ms):
        b=self.buttons[button]
        if b.down or now_ms-b.last_edge<DEBOUNCE_MS:return []
        b.down=True;b.since=now_ms;b.last_edge=now_ms;b.long_sent=False;return []
    def poll(self,now_ms):
        events=[]
        for name,b in self.buttons.items():
            if b.down and not b.long_sent and now_ms-b.since>=self.long_press_ms:b.long_sent=True;events.append(name+'Long')
        return events
    def release(self,button,now_ms):
        b=self.buttons[button]
        if not b.down:return []
        duration=now_ms-b.since;b.down=False;b.last_edge=now_ms
        if b.long_sent:return []
        if duration>=self.long_press_ms:b.long_sent=True;return [button+'Long']
        if duration<DEBOUNCE_MS:return []
        return [button+'Short']
@dataclass
class Controller:
    mode:str='idle'
    talk:bool=False
    generation:int=0
    track:int=-1
    music_count:int=2
    context:dict=field(default_factory=dict)
    def snapshot(self):return {'mode':self.mode,'talk':self.talk,'generation':self.generation,'track':self.track,'context':dict(self.context)}
    def _cancel(self):self.generation+=1;return ['flush_output','cancel_generation','clear_queue','wait_compute_release']
    def handle(self,event):
        if event=='MusicShort':
            if self.music_count<1:raise RuntimeError('No music tracks available')
            effects=self._cancel();self.talk=False;self.context.clear();self.track=(self.track+1)%self.music_count;self.mode='music'
            return effects+[('play_music',self.track)]
        if event=='MusicLong':
            if self.mode!='music':return []
            effects=self._cancel();self.mode='idle';return effects
        if event=='TalkLong':
            effects=self._cancel();self.talk=not self.talk;self.context.clear();self.mode='listening' if self.talk else 'idle'
            return effects+(['listen'] if self.talk else [])
        if event=='TalkShort':
            if self.talk and self.mode=='listening':self.mode='processing';return ['submit_recording']
            # Every short press that stops audible output is one whole
            # interruption: stop it and open the microphone in the same
            # generation.  The runtime says "I am listening." before capture;
            # no second press and no Hello prompt.  This covers music, story
            # and TTS answer playback, and the opening prompt.  Long press
            # still owns talk on/off; a short press while already listening
            # only submits the current recording.
            if self.mode in ('music','speaking','opening') or (not self.talk and self.mode in ('interrupting','interrupted')):
                effects=self._cancel();self.talk=True;self.mode='interrupted';return effects+['listen']
            if self.talk:
                effects=self._cancel();self.mode='listening';return effects+['listen']
        if event=='Goodbye':
            effects=self._cancel();self.talk=False;self.mode='idle';self.context.clear();return effects
        if event=='Stop' and self.talk:
            effects=self._cancel();self.mode='listening';self.context.clear();return effects+['listen']
        return []
    def silence_timeout(self):self.context.clear();return ['clear_context']
    def accept(self,generation):return generation==self.generation
