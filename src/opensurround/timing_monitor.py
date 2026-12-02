"""Reference playback instrumentation; commit return is not wire transmission."""
import time
import resource
import os
import math
import heapq
from array import array

MAX_PCM_BYTES = 256 * 1024 * 1024
MAX_ROWS = 60000
MAX_METRIC_SAMPLES = 180000  # 60 minutes at 20 ms
MAX_SPIKES = 20

class MetricSeries:
    def __init__(self):
        self.values=array('d')
        self.count=0
        self.total=0.0
        self.maximum=None
    def add(self,value):
        if value is None or not math.isfinite(value): return
        self.count+=1
        self.total+=value
        self.maximum=value if self.maximum is None else max(self.maximum,value)
        if len(self.values)<MAX_METRIC_SAMPLES: self.values.append(value)
    def report(self):
        values=sorted(self.values)
        def percentile(p):
            if not values or len(values)!=self.count: return None
            pos=(len(values)-1)*p
            lo=int(pos); hi=min(lo+1,len(values)-1)
            return round(values[lo]+(values[hi]-values[lo])*(pos-lo),3)
        return {'count':self.count,'mean':round(self.total/self.count,3) if self.count else None,
                'max':round(self.maximum,3) if self.maximum is not None else None,
                'p1':percentile(.01),'p5':percentile(.05),'p50':percentile(.5),'p95':percentile(.95),'p99':percentile(.99),'p99_9':percentile(.999),
                'percentiles_complete':len(values)==self.count}


def render_pcm(generator, max_bytes=MAX_PCM_BYTES):
    chunks=[]
    size=0
    for raw in generator:
        size+=len(raw)
        if size>max_bytes:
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
             "nominal_due_ms","pacing_slip_ms","sendspin_timestamp_us","generator_ms")
    def __init__(self,chunk_ms,render_mode,pacing):
        self.chunk_ms=chunk_ms
        self.render_mode=render_mode
        self.pacing=pacing
        self.rows=[]
        self.cpu=[]
        self.zero=None
        self.previous_end=None
        self.cpu_last=None
        self.render={}
        self.truncated=False
        self.metrics={k:MetricSeries() for k in ('commit_ms','commit_gap_ms','generator_ms','pacing_slip_ms','prepare_ms')}
        self.count=0
        self.final_slip=None
        self.spikes=[]
        self.stages={}
        self.stage_spikes={}
    def stage(self,name,seconds,index):
        if not math.isfinite(seconds): return
        value=seconds*1000
        if name not in self.stages:
            self.stages[name]=MetricSeries()
            self.stage_spikes[name]=[]
        metric=self.stages[name]
        metric.add(value)
        heap=self.stage_spikes[name]
        item=(value,metric.count,index)
        if len(heap)<MAX_SPIKES: heapq.heappush(heap,item)
        elif item>heap[0]: heapq.heapreplace(heap,item)
    def begin(self,now):
        self.zero=now
        self.cpu_last=cpu_snapshot()
    def record(self,index,ready,prepared,begin,end,nominal_due,slip,timestamp,generate_ms=None):
        ms=lambda t:round((t-self.zero)*1000,3) if t is not None else None
        timestamp=int(timestamp) if isinstance(timestamp,(int,float)) and math.isfinite(timestamp) else None
        row=[index,index*self.chunk_ms,ms(ready),ms(prepared),ms(begin),ms(end),
             ms(nominal_due),round(slip*1000,3),timestamp,generate_ms]
        self.count+=1
        self.metrics['commit_ms'].add((end-begin)*1000)
        if self.previous_end is not None:
            self.metrics['commit_gap_ms'].add((end-self.previous_end)*1000)
        self.previous_end=end
        self.metrics['generator_ms'].add(generate_ms)
        self.metrics['prepare_ms'].add((prepared-ready)*1000 if prepared is not None and ready is not None else None)
        self.final_slip=row[7]
        self.metrics['pacing_slip_ms'].add(row[7])
        if nominal_due is not None:
            item=(row[7],self.count,row)
            if len(self.spikes)<MAX_SPIKES: heapq.heappush(self.spikes,item)
            elif item[:2]>self.spikes[0][:2]: heapq.heapreplace(self.spikes,item)
        if len(self.rows)<MAX_ROWS: self.rows.append(row)
        else: self.truncated=True
        if self.cpu_last and time.monotonic()-self.cpu_last[0]>=1:
            current=cpu_snapshot()
            self.cpu.append({"elapsed_ms":ms(end),**cpu_delta(self.cpu_last,current)})
            self.cpu_last=current
    def report(self):
        rows=self.rows
        metrics={k:v.report() for k,v in self.metrics.items()}
        return {"schema_version":1,"render_mode":self.render_mode,"pacing":self.pacing,
                "chunk_ms":self.chunk_ms,"render":self.render,"columns":self.columns,
                "chunks":rows,"cpu":self.cpu,"truncated":self.truncated,
                "stage_metrics":{k:v.report() for k,v in self.stages.items()},
                "stage_spikes":{k:[{"ms":round(v,3),"chunk":i,"source_ms":i*self.chunk_ms} for v,_,i in sorted(h,reverse=True)] for k,h in self.stage_spikes.items()},
                "summary":{"chunks":self.count,"trace_chunks":len(rows),"max_commit_ms":metrics['commit_ms']['max'] or 0,
                           "max_commit_gap_ms":metrics['commit_gap_ms']['max'] or 0,
                           "max_generator_ms":metrics['generator_ms']['max'] or 0,
                           "final_pacing_slip_ms":self.final_slip,
                           "max_pacing_slip_ms":metrics['pacing_slip_ms']['max'] or 0,
                           "metrics":metrics,"top_pacing_spikes":[r for _,_,r in sorted(self.spikes,reverse=True)]},
                "limitations":"Monotonic server timestamps; commit completion is library handoff, not socket transmission or client playback. CPU process percent uses one core as 100%."}


def correlate_acoustic(result):
    """Align by nominal PCM frame position, not wall-clock capture start."""
    from .sync_signal import RATE, NAMES, stereo_schedule, CHANNELS
    trace=result["server_timing"]
    rows=trace["chunks"]
    if not rows:return {"points":[],"limitations":"No commit records"}
    purpose=result.get("purpose")
    if purpose=="stereo_fit":
        offsets={NAMES[ch]:offset/RATE*1000 for ch,offset in stereo_schedule(result["fit_pair"],result["fit_mode"])}
        period=3000
    elif purpose=="fit":
        offsets={NAMES[result["fit_channel"]]:0}
        period=3000
    else:
        return {"points":[],"limitations":"Independent acoustic timing alignment currently supported for DeviceFit only"}
    points=[]
    anchors={}
    for obs in result.get("observations",[]):
        ch=obs["channel"]
        if ch not in offsets or obs.get("relative_ms") is None:continue
        pcm=(obs["cycle"]-1)*period+offsets[ch]
        idx=int(pcm//trace["chunk_ms"])
        if idx>=len(rows) or rows[idx][0]!=idx:continue
        row=rows[idx]
        # Commit intervals include deliberate initial preroll. Do not compare
        # acoustic offsets to a fictitious uniform commit schedule in preroll.
        if row[6] is not None and ch not in anchors:
            anchors[ch]=(row[7],obs["relative_ms"])
        anchor=anchors.get(ch)
        points.append({"channel":ch,"cycle":obs["cycle"],"pcm_ms":pcm,
                       "acoustic_ms":obs["relative_ms"],"quality":obs["quality"],
                       "server_slip_ms":row[7]-anchor[0] if anchor and row[6] is not None else None,
                       "acoustic_since_anchor_ms":obs["relative_ms"]-anchor[1] if anchor else None,
                       "commit_ms":round(row[5]-row[4],3)})
    return {"points":points,"limitations":"Aligned by source PCM chunk. Server pacing slip is relative to first post-preroll commit; acoustic offsets are relative to first detected probe. No absolute latency or causal attribution."}
