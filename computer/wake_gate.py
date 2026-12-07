"""Provisional native CTC phrase gate; never substitutes for the actual transcript."""
from pathlib import Path
import json,math
ROOT=Path(__file__).resolve().parent
class WakeGate:
    def __init__(self,path=None):
        self.config=json.loads((Path(path) if path else ROOT/'wake-config.json').read_text(encoding='utf8'))
        self.threshold=float(self.config['threshold'])
        if not math.isfinite(self.threshold) or self.threshold>0:raise RuntimeError('Invalid native CTC wake threshold')
    def evaluate(self,stats):
        score=stats.get('wake_score')
        valid=isinstance(score,(int,float)) and math.isfinite(score) and -1e29<score<=0 and stats.get('wake_sequences',0)>0
        passed=bool(valid and score>=self.threshold)
        return {'wake_score':score,'threshold':self.threshold,'passed':passed,
                'reason':'experimental_score_threshold_met' if passed else 'score_below_threshold' if valid else 'missing_or_invalid_native_score',
                'engine':'pinned_BabyTalk_kws.c_CTC_phrase_score','phrase':'hello buddy',
                'quality_status':self.config['quality_status'],'calibration_scope':self.config['calibration_scope']}
