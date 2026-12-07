"""Pure conversation state transitions, shared by live audio and boundary checks."""
from router import normalize

WAKE='hello buddy'
class Session:
    def __init__(self):self.active=False
    def accept_transcript(self,text):
        n=normalize(text)
        if not self.active:
            if n==WAKE or n.startswith(WAKE+' '):
                self.active=True
                return 'wake',n[len(WAKE):].strip()
            return 'ignore',''
        if n==WAKE:return 'wake',''
        return 'question',text
    def idle(self):self.active=False
    def cancel(self):self.active=False
