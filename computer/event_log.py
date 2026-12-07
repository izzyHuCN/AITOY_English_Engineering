"""Append-only opt-in event diagnostics. Never receives raw microphone audio."""
from datetime import datetime,timezone,timedelta
from pathlib import Path
import json,os,uuid,threading

class EventLog:
    def __init__(self,path=None,source_mode='unspecified'):
        self.path=Path(path) if path else None
        self.source_mode=source_mode;self.session_id=uuid.uuid4().hex
        self.sequence=0;self.log_failed=False
        self.lock=threading.RLock()
        if self.path:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            # Open append-only before the engines or devices are opened. Existing
            # trial records are never truncated, rewritten or marked as passing.
            with self.path.open('a',encoding='utf-8'):pass
    def emit(self,event,**fields):
        with self.lock:return self._emit_locked(event,**fields)
    def _emit_locked(self,event,**fields):
        if any(k in fields for k in ('pcm','raw_audio','audio_bytes')):
            raise ValueError('Raw audio is forbidden in the event log')
        self.sequence+=1
        record={'event':event,**fields,'timestamp':datetime.now(timezone(timedelta(hours=8))).isoformat(),
                'session_id':self.session_id,'pid':os.getpid(),'sequence':self.sequence,'source_mode':self.source_mode}
        line=json.dumps(record,ensure_ascii=False)
        print(line,flush=True)
        if self.path and not self.log_failed:
            try:
                with self.path.open('a',encoding='utf-8') as f:f.write(line+'\n')
            except OSError as exc:
                self.log_failed=True
                raise RuntimeError(f'Local event log failed: {exc}') from exc
        return record
