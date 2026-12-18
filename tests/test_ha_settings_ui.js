/* Lightweight DOM-contract test, not a browser render test. Run with node. */
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');

(async()=>{
  const elements=Object.fromEntries(['haUrl','haToken','haSettingsStatus','haSave','haTest','haForget','settings'].map(id=>[id,{value:'',textContent:'',disabled:false,classList:{contains:()=>true}}]));
  let current={enabled:true,url:'http://homeassistant.local:8123',has_token:true,source:'command_line',revision:0};
  const calls=[];
  const context={
    el:id=>elements[id],token:'dashboard-csrf-token',window:{},confirm:()=>true,
    fetch:async()=>({ok:true,json:async()=>current}),
    dlnaPost:async(action,payload)=>{
      calls.push({action,payload});
      if(action==='ha/settings')current={...current,url:payload.url,source:'saved',revision:1,player_count:3};
      if(action==='ha/disable')current={enabled:false,url:'',has_token:false,source:'disabled',revision:2};
      return current;
    }
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../tools/ha-settings.js'),'utf8'),context);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(elements.haUrl.value,current.url);
  assert.equal(elements.haToken.value,'');
  assert.equal(elements.haSave.disabled,false);
  // Persist existing command-line token without displaying it.
  elements.haSave.onclick();
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(JSON.parse(JSON.stringify(calls[0])),{action:'ha/settings',payload:{url:current.url,token:''}});
  assert.match(elements.haSettingsStatus.textContent,/Settings saved/);
  // New token is sent only in the authenticated POST; clear input immediately.
  elements.haToken.value='synthetic-replacement';
  elements.haSave.onclick();
  assert.equal(elements.haToken.value,'');
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(calls[1].payload.token,'synthetic-replacement');
  assert.doesNotMatch(elements.haSettingsStatus.textContent,/synthetic-replacement/);
  context.window.haSettingsView({active:true,ha_revision:1});
  assert.equal(elements.haSave.disabled,true);
  context.window.haSettingsView({active:false,ha_revision:1});
  elements.haForget.onclick();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(elements.haUrl.value,'');
  assert.equal(elements.haTest.disabled,true);
  assert.match(elements.haSettingsStatus.textContent,/disabled/);
  console.log('HA settings DOM contract passed (mock elements).');
})().catch(err=>{console.error(err);process.exitCode=1;});
