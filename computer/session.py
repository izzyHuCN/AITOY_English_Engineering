"""Pure conversation state transitions, shared by live audio and boundary checks."""
from router import normalize

WAKE='hello buddy'
class Session:
    def __init__(self):self.active=False;self.activation_source='none'
    def accept_transcript(self,text,wake_passed=False):
        n=normalize(text)
        if not self.active:
            if wake_passed:
                self.active=True;self.activation_source='voice_ctc_experimental'
                # Strip a prefix only when it is in the ACTUAL decoded text.
                # If decoding differs, acknowledge the scored wake and ask for
                # the next utterance; never invent or replace a transcript.
                question=n[len(WAKE):].strip() if n==WAKE or n.startswith(WAKE+' ') else ''
                return 'wake',question
            return 'ignore',''
        if n==WAKE:return 'wake',''
        return 'question',text
    def activate_manual(self):self.active=True;self.activation_source='manual_diagnostic'
    def idle(self):self.active=False;self.activation_source='none'
    def cancel(self):self.idle()
