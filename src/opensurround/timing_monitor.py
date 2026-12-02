"""Reference playback instrumentation; commit return is not wire transmission."""
import time
import resource
import os
import math

MAX_PCM_BYTES = 256 * 1024 * 1024
MAX_ROWS = 60000

def render_pcm(generator):
    chunks=[]
    size=0
    for raw in generator:
        size+=len(raw)
        if size>MAX_PCM_BYTES:
            raise ValueError("Pre-render exceeds memory budget")
        chunks.append(raw)
    return chunks

def cpu_snapshot():
    usage=resource.getrusage(resource.RUSAGE_SELF)
    system=None
    try:
        with open("/proc/stat") as f:
            fields=list(map(int,f.readline().split()[1:9]))
        system=(sum(fields),fields[3]+fields[4])
    except (OSError,ValueError,IndexError):
        pass
    return (time.monotonic(),usage.ru_utime+usage.ru_stime,system)

def cpu_delta(a,b):
    elapsed=b[0]-a[0]
    system=None
    if a[2] and b[2]:
        total=b[2][0]-a[2][0]
        if total>0:
            system=100*(1-(b[2][1]-a[2][1])/total)
    return {"process_pct_one_core":round(100*(b[1]-a[1])/elapsed,2) if elapsed>0 else None,
            "system_pct":round(system,2) if system is not None else None}

class TimingMonitor:
    columns=("chunk","pcm_ms","ready_ms","prepare_ms","commit_begin_ms","commit_end_ms",
             "nominal_due_ms","pacing_slip_ms","sendspin_timestamp_us")
    def __init__(self,chunk_ms,render_mode,pacing):
        self.chunk_ms=chunk_ms
        self.render_mode=render_mode
        self.pacing=pacing
        self.rows=[]
        self.cpu=[]
        self.zero=None
        self.cpu_last=None
        self.render={}
        self.truncated=False
    def begin(self,now):
        self.zero=now
        self.cpu_last=cpu_snapshot()
    def record(self,index,ready,prepared,begin,end,nominal_due,slip,timestamp):
        if len(self.rows)>=MAX_ROWS:
            self.truncated=True
            return
        ms=lambda t:round((t-self.zero)*1000,3) if t is not None else None
        timestamp=int(timestamp) if isinstance(timestamp,(int,float)) and math.isfinite(timestamp) else None
        self.rows.append([index,index*self.chunk_ms,ms(ready),ms(prepared),ms(begin),ms(end),
                          ms(nominal_due),round(slip*1000,3),timestamp])
        if self.cpu_last and end-self.zero>=len(self.cpu)+1:
            current=cpu_snapshot()
            self.cpu.append({"elapsed_ms":ms(end),**cpu_delta(self.cpu_last,current)})
            self.cpu_last=current
    def report(self):
        rows=self.rows
        gaps=[b[5]-a[5] for a,b in zip(rows,rows[1:])]
        commits=[r[5]-r[4] for r in rows]
        return {"schema_version":1,"render_mode":self.render_mode,"pacing":self.pacing,
                "chunk_ms":self.chunk_ms,"render":self.render,"columns":self.columns,
                "chunks":rows,"cpu":self.cpu,"truncated":self.truncated,
                "summary":{"chunks":len(rows),"max_commit_ms":round(max(commits,default=0),3),
                           "max_commit_gap_ms":round(max(gaps,default=0),3),
                           "final_pacing_slip_ms":rows[-1][7] if rows else None,
                           "max_pacing_slip_ms":max((r[7] for r in rows),default=0)},
                "limitations":"Monotonic server timestamps; commit completion is library handoff, not socket transmission or client playback. CPU process percent uses one core as 100%."}
