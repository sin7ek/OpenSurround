"""Explicit sample-clock timeline for the isolated PCM protocol lab."""
from .timing_monitor import MetricSeries

class MasterTimeline:
    def __init__(self, clock, rate, lead_ms, minimum_lead_us=50_000):
        self.clock=clock
        self.rate=rate
        self.lead_us=lead_ms*1000
        self.minimum_lead_us=minimum_lead_us
        self.origin_us=None
        self.frames=0
        self.commits=0
        self.min_before_us=None
        self.min_after_us=None
        self.failure=None
        self.metrics={phase:MetricSeries() for phase in ("before","after")}
        self.windows=[]
        self.window=None
        self.recovery=None
        self.recovery_streak=0

    def begin_recovery(self):
        self.recovery={"start_us":self.clock.now_us(),"threshold_us":max(self.minimum_lead_us,int(self.lead_us*.95)),"required_consecutive":5,"elapsed_ms":None}
        self.recovery_streak=0

    def timestamp(self):
        if self.origin_us is None:
            self.origin_us=self.clock.now_us()+self.lead_us
        return self.origin_us+self.frames*1_000_000//self.rate

    def delay(self):
        if self.origin_us is None:
            return 0
        return max(0,(self.timestamp()-self.clock.now_us()-self.lead_us)/1_000_000)

    def check(self, timestamp, phase):
        lead=timestamp-self.clock.now_us()
        key="min_before_us" if phase=="before" else "min_after_us"
        old=getattr(self,key)
        setattr(self,key,lead if old is None else min(old,lead))
        self.metrics[phase].add(lead/1000)
        # One-second envelopes at 20 ms, bounded to 3601 bins per hour.
        second=self.frames//self.rate
        if self.window is None or self.window["second"]!=second:
            self.window={"second":second}
            if len(self.windows)<3601:self.windows.append(self.window)
        for suffix,op in (("min",min),("max",max)):
            field=phase+"_"+suffix+"_us"
            self.window[field]=op(self.window.get(field,lead),lead)
        if lead<self.minimum_lead_us:
            self.failure={"phase":phase,"frame_offset":self.frames,"timestamp_us":timestamp,
                          "lead_us":lead,"minimum_lead_us":self.minimum_lead_us}
            raise RuntimeError(f"Master timeline deadline reserve exhausted ({phase}): {lead} us")
        return lead

    def accept(self, expected, actual, frames):
        if type(actual) is not int or actual!=expected:
            self.failure={"phase":"sdk_timestamp","frame_offset":self.frames,"expected_us":expected,"actual_us":actual}
            raise RuntimeError("SDK did not preserve explicit master timestamp")
        self.check(expected,"after")
        if self.recovery is not None and self.recovery["elapsed_ms"] is None:
            self.recovery_streak=self.recovery_streak+1 if expected-self.clock.now_us()>=self.recovery["threshold_us"] else 0
            if self.recovery_streak>=self.recovery["required_consecutive"]:
                self.recovery["elapsed_ms"]=(self.clock.now_us()-self.recovery["start_us"])/1000
                self.recovery["frame_offset"]=self.frames
        self.frames+=frames
        self.commits+=1

    def report(self):
        return {"mode":"explicit","origin_us":self.origin_us,"frames":self.frames,"commits":self.commits,
                "target_lead_us":self.lead_us,"minimum_lead_us":self.minimum_lead_us,
                "min_before_us":self.min_before_us,"min_after_us":self.min_after_us,"failure":self.failure,
                "lead_metrics_ms":{k:v.report() for k,v in self.metrics.items()},
                "recovery":self.recovery,"lead_windows":self.windows,"lead_windows_complete":self.frames//self.rate<=3600}
