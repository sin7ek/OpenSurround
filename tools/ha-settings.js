/* Authenticated dashboard settings: no credential in localStorage or GET. */
(() => {
  const url=el('haUrl'), secret=el('haToken'), info=el('haSettingsStatus');
  let config=null, busy=false, loading=false, active=false, dirty=false;
  function buttons(){
    const locked=busy||loading||active;
    url.disabled=secret.disabled=locked;
    el('haSave').disabled=locked||!token;
    el('haTest').disabled=locked||!token||!config?.enabled;
    el('haForget').disabled=locked||!token||!(config?.enabled||config?.source==='error');
  }
  function show(c,message){
    config=c;
    url.value=c.url||'';
    secret.value='';
    secret.placeholder=c.has_token?'Saved token (leave blank to keep)':'Paste access token';
    dirty=false;
    info.textContent=message||c.error||(
      c.enabled?(c.source==='command_line'?'Configuration supplied by startup arguments. Save to persist in Settings.':'Home Assistant configured. Test or scan for players.')
        :'Home Assistant not configured. Channel measurements remain available.');
    buttons();
  }
  async function load(){
    if(busy||loading||dirty)return;
    loading=true;buttons();
    try{
      const response=await fetch('/api/acoustic/ha/settings',{cache:'no-store'});
      if(!response.ok)throw Error('Settings HTTP '+response.status);
      show(await response.json());
    }catch(e){info.textContent=e.message;}
    finally{loading=false;buttons();}
  }
  url.oninput=secret.oninput=()=>{dirty=true;};
  window.haSettingsPage=()=>load();
  window.haSettingsView=a=>{
    active=a.active;
    if(config&&config.revision!==a.ha_revision&&!dirty&&!busy&&el('settings').classList.contains('active'))load();
    buttons();
  };
  async function edit(action,payload){
    if(busy||loading||active)return;
    busy=true;buttons();
    info.textContent=action==='disable'?'Disabling Home Assistant…':'Checking Home Assistant…';
    try{
      const c=await dlnaPost('ha/'+action,payload);
      show(c,action==='disable'?'Home Assistant disabled; saved token forgotten.':('Connection successful · '+c.player_count+' media players found.'+(action==='settings'?' Settings saved.':'')));
    }catch(e){
      info.textContent=e.message+' · Existing saved settings unchanged.';
      if(action==='settings'){secret.value='';dirty=true;}
    }finally{busy=false;buttons();}
  }
  el('haSave').onclick=()=>{
    const payload={url:url.value.trim(),token:secret.value.trim()};
    if(!payload.url){info.textContent='Enter the Home Assistant URL.';return;}
    secret.value='';
    edit('settings',payload);
  };
  el('haTest').onclick=()=>edit('test',{});
  el('haForget').onclick=()=>{
    if(confirm('Disable Home Assistant and forget its saved token? Channel measurements will continue without HA.'))edit('disable',{});
  };
  buttons();if(el('settings').classList.contains('active'))load();
})();
