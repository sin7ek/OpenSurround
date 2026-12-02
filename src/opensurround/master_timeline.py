"""Explicit sample-clock timeline for the isolated PCM protocol lab."""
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
        self.frames+=frames
        self.commits+=1

    def report(self):
        return {"mode":"explicit","origin_us":self.origin_us,"frames":self.frames,"commits":self.commits,
                "target_lead_us":self.lead_us,"minimum_lead_us":self.minimum_lead_us,
                "min_before_us":self.min_before_us,"min_after_us":self.min_after_us,"failure":self.failure}
