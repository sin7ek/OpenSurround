/* Standalone channel-calibration page; uses the existing capture and library APIs. */
(() => {
  const names = ['FL','FR','C','SL','SR'];
  const colors = ['#78a9ed','#e9b55f','#70d6b1','#c19af5','#f18c8c'];
  const storage = 'openacoustic.channels.v1';
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(storage) || '{}') || {}; } catch (_) {}
  const fields = ['chSession','chPosition','chMic','chAngle','chPeak'];
  function newSessionLabel() {
    const d=new Date(); return 'Calibration '+d.toLocaleDateString('sv-SE')+' '+d.toLocaleTimeString('en-GB');
  }
  for (const id of fields) if (typeof saved[id] === 'string') el(id).value = saved[id];
  let autoSession=newSessionLabel();
  if(!el('chSession').value.trim())el('chSession').value=autoSession;
  if(!el('chPosition').value.trim())el('chPosition').value='MLP';
  const session=()=>el('chSession').value.trim()||autoSession;
  const position=()=>el('chPosition').value.trim()||'MLP';
  let haPlayers=[], haOrigin=saved.haOrigin||"", haRevision=null;
  const haMapping = saved.haMapping && typeof saved.haMapping==='object' ? saved.haMapping : {};
  let devices = [], runs = [], report = null, status = null, pending = null, pass = null,
      sending = false, analyzing = false, stopped = false, selections = {}, readSequence=0;
  const rows = {};
  function remember() {
    try {
      const data = Object.fromEntries(fields.map(id=>[id,el(id).value]));
      data.haMapping=haMapping;data.haOrigin=haOrigin;
      data.mapping = Object.fromEntries(names.map(k=>[k,{
        renderer: rows[k].renderer.value, output:rows[k].output.value,
        gain:rows[k].gain.value,eq:rows[k].eq.value,notes:rows[k].notes.value
      }]));
      localStorage.setItem(storage, JSON.stringify(data));
    } catch (_) {}
  }
  function invalidate() {
    pass = null; el('chSafe').checked = false; remember(); buttons();
  }
  function input(placeholder, max, value) {
    const n = document.createElement('input'); n.placeholder=placeholder; n.maxLength=max;
    n.value=typeof value==='string'?value:''; n.oninput=invalidate; return n;
  }
  function labeled(label,node) {const l=tag('label',label);l.append(node);return l;}
  for (const k of names) {
    const cfg = saved.mapping?.[k] || {};
    const renderer=document.createElement('select'),output=document.createElement('select');
    renderer.append(new Option('Scan and select renderer',cfg.renderer||''));
    output.append(new Option('Left','left'),new Option('Right','right'),new Option('Mono (dual signal)','mono'));
    output.value=cfg.output||({FL:'left',FR:'right',C:'mono',SL:'left',SR:'right'}[k]);
    output.onchange=invalidate;
    renderer.onchange=()=>{fillHA(k);invalidate();};
    const ha=document.createElement('select'),haLabel=labeled('Home Assistant player (optional)',ha);
    haLabel.hidden=true;
    ha.onchange=()=>{
      if(renderer.value)haMapping[renderer.value]=ha.value;
      for(const n of names)fillHA(n);
      invalidate();
    };
    const gain=input('WiiM volume, amp setting',160,cfg.gain),eq=input('EQ / RoomFit profile or OFF',160,cfg.eq),
          notes=input('Optional notes / speaker model',300,cfg.notes);
    const noise=tag('button','Pink noise'),sweep=tag('button','Measure sweep'),info=tag('small','');
    noise.onclick=()=>capture(k,'level'); sweep.onclick=()=>capture(k,'sweep');
    const card=tag('div',''), grid=tag('div',''); grid.className='appearance-grid';
    card.style.cssText='padding:12px 0;border-bottom:1px solid var(--border)';
    grid.append(labeled('Renderer',renderer),labeled('Output',output),haLabel);
    const optional=tag('details',''),manual=tag('div','');
    optional.append(tag('summary','Optional manual metadata'));
    manual.className='appearance-grid';
    manual.append(labeled('Gain / amplifier setting',gain),labeled('EQ / RoomFit',eq),labeled('Notes',notes));
    optional.append(manual);
    const actions=tag('p','');actions.append(noise,' ',sweep,' ',info);
    card.append(tag('h4',k),grid,optional,actions);el('chMap').append(card);
    rows[k]={renderer,output,ha,haLabel,gain,eq,notes,noise,sweep,info};
  }
  function fillHA(k) {
    const r=rows[k];if(!r)return;
    const mapped=haMapping[r.renderer.value]||'';
    r.ha.replaceChildren(new Option('No HA mapping',''));
    for(const d of haPlayers)r.ha.append(new Option(d.name+' · '+d.entity_id+(d.available?'':' (unavailable)'),d.entity_id));
    if(mapped&&!haPlayers.some(d=>d.entity_id===mapped))r.ha.append(new Option(mapped+' (saved mapping)',mapped));
    r.ha.value=mapped;
  }
  for(const k of names)fillHA(k);
  function context(k) {
    const r=rows[k];
    return {speaker:k,stage:el('chStage').value,output:r.output.value,
            session:session(),position:position(),
            gain:r.gain.value.trim(),eq:r.eq.value.trim(),notes:r.notes.value.trim(),
            orientation:Number(el('chAngle').value),isolated:true,
            ...(status?.ha_enabled&&r.ha.value?{ha_entity:r.ha.value}:{})};
  }
  function request(k) {
    const r=rows[k], dev=devices.find(d=>d.identity===r.renderer.value), ctx=context(k);
    if (!dev) throw Error('Scan and select a current renderer for '+k);
    if (!el('chSafe').checked) throw Error('Confirm safe listening volume and isolated routing first');
    // Catch duplicate or ambiguous physical output mappings before playing.
    for (const other of names.filter(n=>n!==k)) {
      const o=rows[other];
      if(o.renderer.value===r.renderer.value &&
         (o.output.value===r.output.value || o.output.value==='mono' || r.output.value==='mono'))
        throw Error('Conflicting output mapping: '+k+' / '+other);
    }
    return {renderer:dev.id,kind:r.output.value,channel:Number(el('chMic').value),
      orientation:ctx.orientation,volume_ack:true,peak_dbfs:Number(el('chPeak').value),
      channel_calibration:ctx};
  }
  function identity(req) {return JSON.stringify(req);}
  function buttons() {
    const locked=Boolean(sending||pending||status?.active);
    const available=!!token && status?.devices?.length===1 && !locked;
    el('chScan').disabled=!token||locked;
    el('chNewSession').disabled=locked||analyzing;
    el('chHaScan').disabled=!token||locked||!status?.ha_enabled;
    el('dlnaScan').disabled ||= locked;
    el('chStop').disabled=!locked;
    for(const id of [...fields,'chStage','chIp','chSafe'])el(id).disabled=locked;
    for(const k of names){
      const r=rows[k];
      for(const field of ['renderer','output','gain','eq','notes'])r[field].disabled=locked;
      r.haLabel.hidden=!status?.ha_enabled;
      r.ha.disabled=locked||!r.renderer.value;
      r.noise.disabled=!available||!devices.some(d=>d.identity===r.renderer.value);
      let eligible=false;
      try{eligible=pass?.key===identity(request(k))&&Date.now()-pass.at<290000;}catch(_){}
      r.sweep.disabled=!available||!eligible;
    }
  }
  window.channelRenderers = list => {
    devices=list;pass=null;el('chSafe').checked=false;
    for (const k of names) {
      const s=rows[k].renderer,prev=s.value;
      s.replaceChildren(new Option('Select renderer',''));
      for(const d of devices)s.append(new Option(d.name+' · '+d.peer,d.identity));
      if(devices.some(d=>d.identity===prev))s.value=prev;
      else if(prev){const o=new Option('Previously mapped renderer not found',prev);o.disabled=true;s.append(o);s.value=prev;}
    }
    for(const k of names)fillHA(k);
    el('chScanStatus').textContent=list.length+' renderer(s) found';remember();buttons();
  };
  el('chScan').onclick=async()=>{
    sending=true;buttons();el('chScanStatus').textContent='Scanning…';
    try{await scanRenderers(el('chIp').value);}catch(e){el('chScanStatus').textContent=e.message;}
    finally{sending=false;buttons();}
  };
  function changeSeries() {
    selections={};report=null;el('chResults').replaceChildren();el('chExport').disabled=true;draw();refreshRuns();
  }
  for(const id of fields){el(id).onchange=()=>{
    if(id==='chSession'&&!el(id).value.trim())el(id).value=autoSession;
    if(id==='chPosition'&&!el(id).value.trim())el(id).value='MLP';
    invalidate();if(id==='chSession'||id==='chPosition')changeSeries();
  };}
  el('chNewSession').onclick=()=>{
    autoSession=newSessionLabel();el('chSession').value=autoSession;el('chStage').value='before';
    invalidate();changeSeries();
  };
  el('chHaScan').onclick=async()=>{
    sending=true;buttons();el('chHaStatus').textContent='Reading HA players…';
    try{
      const data=await dlnaPost('ha/players',{});haPlayers=data.players;
      for(const k of names)fillHA(k);
      el('chHaStatus').textContent=haPlayers.length+' media players found · select the corresponding WiiM.';
    }catch(e){el('chHaStatus').textContent='HA unavailable: '+e.message+' · measurement remains available.';}
    finally{sending=false;buttons();}
  };
  el('chStage').onchange=invalidate;
  el('chSafe').onchange=()=>{if(!el('chSafe').checked)pass=null;buttons();};
  async function capture(k,mode) {
    if(sending||pending||status?.active)return;
    try{
      const req=request(k), key=identity(req);
      if(mode==='sweep'&&pass?.key!==key)throw Error('Repeat the pink noise level check after changing settings');
      sending=true;stopped=false;buttons();el('chStatus').textContent=k+' · submitting '+mode;
      const previous=status?.result?.finished;
      await dlnaPost(mode,{...req,...(mode==='sweep'?{label:'Channel | '+req.channel_calibration.stage+' | '+k}: {})});
      pending={k,mode,key,previous};pass=null;
      rows[k].info.textContent=mode==='level'?'Noise check running…':'Sweep running…';
    }catch(e){el('chStatus').textContent=e.message;}
    finally{sending=false;buttons();}
  }
  el('chStop').onclick=async()=>{
    if(sending)return;
    sending=true;stopped=true;pass=null;buttons();
    try{await dlnaPost('cancel',{});el('chStatus').textContent='Stopping…';}
    catch(e){el('chStatus').textContent=e.message;}
    finally{sending=false;buttons();}
  };
  window.channelView = a => {
    status=a;
    if(haRevision!==null&&haRevision!==a.ha_revision){
      pass=null;el('chSafe').checked=false;
    }
    haRevision=a.ha_revision;
    if(a.ha_origin&&a.ha_origin!==haOrigin){
      if(haOrigin){for(const key of Object.keys(haMapping))delete haMapping[key];haPlayers=[];pass=null;el('chSafe').checked=false;}
      haOrigin=a.ha_origin;
      for(const k of names)fillHA(k);
      remember();
    }
    el('chHaControls').hidden=!a.ha_enabled;
    const ip=el('chIp'),prior=ip.value;
    const interfaces=a.interfaces||[];
    if (JSON.stringify([...ip.options].map(o=>o.value))!==JSON.stringify(interfaces.map(i=>i.ip))){
      ip.replaceChildren(...interfaces.map(i=>new Option(i.interface+' · '+i.ip,i.ip)));
      if(interfaces.some(i=>i.ip===prior))ip.value=prior;
      else if(interfaces.some(i=>i.ip===location.hostname))ip.value=location.hostname;
    }
    const result=a.result;
    if(pending&&!a.active&&result&&result.finished!==pending.previous){
      const {k,mode,key}=pending;pending=null;
      if(stopped||result.state==='failed'){
        rows[k].info.textContent=stopped?'Cancelled':result.error||'Capture failed';
        el('chStatus').textContent=k+' · '+rows[k].info.textContent;
      }else if(mode==='level'&&result.channel_calibration?.speaker===k&&result.level){
        const l=result.level;
        rows[k].info.textContent=l.state+' · '+l.rms_dbfs.toFixed(1)+' dBFS · SNR '+l.estimated_snr_db.toFixed(1)+' dB';
        if(['ready','acceptable'].includes(l.state))pass={key,at:Date.now(),finished:result.finished};
        el('chStatus').textContent=k+' · '+rows[k].info.textContent;
      }else if(mode==='sweep'&&result.response?.channel_calibration?.speaker===k){
        rows[k].info.textContent='Saved · '+result.response.estimated_snr_db.toFixed(1)+' dB SNR'+haSummary(result.response.channel_calibration);
        el('chStatus').textContent=k+' · saved in Library';
        refreshRuns(result.response);
      }else el('chStatus').textContent='Capture result did not match request; repeat.';
    }
    if(pass && (a.active || a.result?.finished!==pass.finished))pass=null;
    buttons();
  };
  function renderRuns() {
    const root=el('chRuns'),table=tag('table',''),head=tag('tr','');
    for(const t of ['Speaker','Before','After (optional)'])head.append(tag('th',t));table.append(head);
    for(const k of names){
      const row=tag('tr','');row.append(tag('td',k));
      for(const stage of ['before','after']){
        const field=stage+k,s=document.createElement('select');s.style.maxWidth='100%';
        s.append(new Option('Select measurement',''));
        for(const r of runs.filter(r=>r.channel_calibration?.speaker===k&&r.channel_calibration?.stage===stage&&
            r.channel_calibration.session===session()&&r.channel_calibration.position===position())){
          s.append(new Option(new Date(r.created*1000).toLocaleString()+ (r.channel_calibration.eq?' · '+r.channel_calibration.eq:'')+haSummary(r.channel_calibration),r.id));
        }
        if([...s.options].some(o=>o.value===selections[field]))s.value=selections[field];
        s.disabled=analyzing;s.onchange=()=>{selections[field]=s.value;report=null;el('chExport').disabled=true;el('chResults').replaceChildren();draw();};
        const td=tag('td','');td.append(s);row.append(td);
      }
      table.append(row);
    }
    root.replaceChildren(table);
  }
  async function refreshRuns(newRun){
    const seq=++readSequence;
    try{
      const r=await fetch('/api/acoustic/library',{cache:'no-store'});if(!r.ok)throw Error(r.status);
      const data=await r.json();if(seq!==readSequence)return;runs=data;
      if(newRun){const c=newRun.channel_calibration;selections[c.stage+c.speaker]=newRun.id;}
      renderRuns();
    }catch(e){el('chAnalysisStatus').textContent='Library: '+e.message;}
  }
  window.channelPage=()=>{refreshRuns();draw();};
  el('chReload').onclick=()=>refreshRuns();
  function fmt(n){return Number(n).toFixed(2);}
  async function analyze(optimize){
    if(analyzing)return;
    try{
      const ids=stage=>names.map(k=>selections[stage+k]).filter(id=>id&&runs.some(r=>r.id===id&&r.channel_calibration?.session===session()&&r.channel_calibration?.position===position()));
      const before=ids('before'),after=ids('after');
      if(before.length!==5||![0,5].includes(after.length))throw Error('Select exactly five Before and either zero or five After measurements.');
      analyzing=true;el('chAnalyze').disabled=el('chOptimize').disabled=true;renderRuns();
      el('chAnalysisStatus').textContent='Analyzing…';report=null;el('chExport').disabled=true;el('chResults').replaceChildren();draw();
      report=await dlnaPost('channels',{before,after,low:Number(el('chLow').value),high:Number(el('chHigh').value),optimize});
      renderReport();draw();el('chExport').disabled=false;
      el('chAnalysisStatus').textContent='Fixed original FL/FR reference · '+report.session+' · '+report.position;
    }catch(e){el('chAnalysisStatus').textContent=e.message;}
    finally{analyzing=false;el('chAnalyze').disabled=el('chOptimize').disabled=false;renderRuns();}
  }
  el('chAnalyze').onclick=()=>analyze(false);el('chOptimize').onclick=()=>analyze(true);
  function haSummary(c){
    const ha=c?.home_assistant;if(!ha)return '';
    if(ha.status!=='reported')return ' · HA '+ha.status.replaceAll('_',' ');
    const a=ha.attributes||{},items=[];
    if(typeof a.volume_level==='number')items.push('HA volume '+Math.round(a.volume_level*100)+'%');
    if(a.sound_mode)items.push('EQ '+a.sound_mode);
    for(const [id,v] of Object.entries(ha.related_entities||{})){
      if(v.state==null||['unknown','unavailable'].includes(v.state))continue;
      if(/_(parametric_eq_preset|peq_preset|roomfit|room_fit|roomfit_preset|roomfit_profile|channel_balance|pre_gain|pregain)$/.test(id))
        items.push(id.split('.').at(-1).replace(ha.entity_id.split('.').at(-1)+'_','').replaceAll('_',' ')+' '+v.state+(v.unit_of_measurement?' '+v.unit_of_measurement:''));
    }
    return ' · '+(items.length?items.join(' · '):'HA metadata saved');
  }
  function captureSummary(c) {
    return [c.gain,c.eq].filter(Boolean).join(' · ')+(c.gain||c.eq?'':'Manual metadata not recorded')+haSummary(c);
  }
  function renderReport(){
    const table=tag('table',''),head=tag('tr',''),root=el('chResults');
    for(const t of ['Speaker','Level vs ref (dB)','Trim (dB)','Trim after PEQ (dB)','Shape RMS · before → predicted',...(report.has_after?['After vs ref (dB)','Remaining trim (dB)','After shape RMS (dB)']:[])])head.append(tag('th',t));
    table.append(head);
    for(const r of report.channels){
      const tr=tag('tr','');
      for(const v of [r.speaker,fmt(-r.trim_db),fmt(r.trim_db),fmt(r.trim_after_peq_db),fmt(r.shape_rms_db)+' → '+fmt(r.predicted_shape_rms_db),...(report.has_after?[fmt(-r.remaining_trim_db),fmt(r.remaining_trim_db),fmt(r.after_shape_rms_db)]:[])])tr.append(tag('td',v));
      table.append(tr);
    }
    root.replaceChildren(table,tag('p','Positive trim = raise the channel, negative = attenuate. Preserve digital/amp headroom (or attenuate other channels instead).'));
    for(const r of report.channels){
      root.append(tag('h4',r.speaker+' · '+r.capture.renderer.name+' / '+r.capture.output),tag('small','Before: '+captureSummary(r.capture)+(r.after_capture?' | After: '+captureSummary(r.after_capture):'')));
      root.append(tag('p',r.peq.length?r.peq.map(f=>'PK '+f.frequency+' Hz / '+f.gain_db+' dB / Q '+f.q).join(' · '):'No additional PEQ cuts suggested.'));
    }
    root.append(tag('p',report.qualification));
  }
  function draw(){
    const canvas=el('chChart'),w=Math.max(240,canvas.clientWidth),h=340,dpr=window.devicePixelRatio||1;
    canvas.width=w*dpr;canvas.height=h*dpr;const ctx=canvas.getContext('2d');ctx.scale(dpr,dpr);
    el('chLegend').textContent='';if(!report)return;
    const f=report.frequency_hz,selected=el('chPlotSpeaker').value,mode=el('chPlotMode').value;
    const series=[{name:'FL/FR reference',values:report.target_db,color:chartColor('muted'),dash:[4,3]}];
    for(const [i,r] of report.channels.entries()){
      if(selected&&r.speaker!==selected)continue;
      if(mode==='before'||mode==='compare')series.push({name:r.speaker+' before',values:r.before_db,color:colors[i],dash:[]});
      if(mode==='predicted'||mode==='compare')series.push({name:r.speaker+' predicted',values:r.predicted_db,color:colors[i],dash:[6,4]});
      if((mode==='after'||mode==='compare')&&r.after_db)series.push({name:r.speaker+' after',values:r.after_db,color:colors[i],dash:[2,3]});
    }
    const all=series.flatMap(s=>s.values),lo=Math.floor(Math.min(...all)/5)*5,hi=Math.max(lo+5,Math.ceil(Math.max(...all)/5)*5);
    const l=48,r=w-12,t=12,b=h-25,x=v=>l+Math.log(v/f[0])/Math.log(f.at(-1)/f[0])*(r-l),y=v=>b-(v-lo)/(hi-lo)*(b-t);
    ctx.font='11px system-ui';ctx.strokeStyle=chartColor('border');ctx.fillStyle=chartColor('muted');
    for(let i=0;i<=5;i++){const v=lo+i*(hi-lo)/5;ctx.beginPath();ctx.moveTo(l,y(v));ctx.lineTo(r,y(v));ctx.stroke();ctx.fillText(v.toFixed(1),2,y(v)+3);}
    for(const v of [20,50,100,200,500,1000,2000,5000,10000,20000]){if(v<f[0]||v>f.at(-1))continue;ctx.beginPath();ctx.moveTo(x(v),t);ctx.lineTo(x(v),b);ctx.stroke();ctx.fillText(v>=1000?v/1000+'k':v,x(v)-8,h-7);}
    for(const s of series){ctx.strokeStyle=s.color;ctx.setLineDash(s.dash);ctx.beginPath();s.values.forEach((v,i)=>i?ctx.lineTo(x(f[i]),y(v)):ctx.moveTo(x(f[i]),y(v)));ctx.stroke();const span=tag('span',s.name+' · ');span.style.color=s.color;el('chLegend').append(span);}
    ctx.setLineDash([]);
    if(mode==='after'&&!report.has_after)el('chLegend').append('No after measurements selected.');
  }
  el('chPlotSpeaker').onchange=el('chPlotMode').onchange=draw;
  window.addEventListener('resize',()=>{if(el('channels').classList.contains('active'))draw();});
  el('chExport').onclick=()=>{
    if(!report)return;const u=URL.createObjectURL(new Blob([JSON.stringify(report,null,2)],{type:'application/json'}));
    const a=tag('a','');a.href=u;a.download='channel-calibration.json';a.click();setTimeout(()=>URL.revokeObjectURL(u),1000);
  };
  remember();buttons();if(el('channels').classList.contains('active'))window.channelPage();
})();
