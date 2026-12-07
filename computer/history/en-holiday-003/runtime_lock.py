"""Cross-process file lock for the single audio demo instance on Windows."""
from pathlib import Path
import os
ROOT=Path(__file__).resolve().parent
class DemoLock:
    def __init__(self):
        import msvcrt
        path=ROOT/'output/demo.lock';path.parent.mkdir(exist_ok=True)
        self.file=path.open('a+b')
        self.file.seek(0,2)
        if self.file.tell()==0:self.file.write(b'0');self.file.flush()
        self.file.seek(0)
        try:msvcrt.locking(self.file.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            self.file.close();raise RuntimeError('Another English audio Demo is already running. Close it before starting this one.')
    def close(self):
        import msvcrt
        if not self.file.closed:
            self.file.seek(0);msvcrt.locking(self.file.fileno(),msvcrt.LK_UNLCK,1);self.file.close()
