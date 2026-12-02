"""Enhance the installed ttyd HTML, without downloading a remote frontend."""
import re
import sys
from pathlib import Path

SCRIPT = r"""<script>
(() => {
  let socket = null;
  const Native = window.WebSocket;
  window.WebSocket = new Proxy(Native, {construct(target,args) {
    const ws = new target(...args);
    const url = new URL(args[0], location.href);
    if(url.host === location.host && url.pathname === '/ws') socket = ws;
    return ws;
  }});
  function send(value) {
    if(!socket || socket.readyState !== Native.OPEN) return false;
    socket.send(new TextEncoder().encode('0'+value));
    return true;
  }
  window.addEventListener('DOMContentLoaded', () => {
    const panel = document.createElement('div');
    panel.style.cssText='position:fixed;z-index:9999;top:0;right:0;max-width:95vw;background:#182330;color:white;padding:6px;border-radius:0 0 0 8px;font:14px system-ui;';
    const label=document.createElement('label'), toggle=document.createElement('input');
    toggle.type='checkbox'; toggle.checked=false;
    label.append(toggle,document.createTextNode(' Show extra keys'));
    panel.append(label);
    const bar=document.createElement('div');bar.hidden=true;
    bar.style.cssText='max-width:360px;flex-wrap:wrap;gap:4px;padding-top:6px';
    const keys={'Esc':'\x1b','Tab':'\t','Enter':'\r','Backspace':'\x7f','Home':'\x1b[H','End':'\x1b[F','PgUp':'\x1b[5~','PgDn':'\x1b[6~','Del':'\x1b[3~','←':'\x1b[D','↑':'\x1b[A','↓':'\x1b[B','→':'\x1b[C','Ctrl+C':'\x03','Ctrl+D':'\x04','Ctrl+Z':'\x1a','Ctrl+L':'\x0c'};
    for(const [name,value] of Object.entries(keys)){
      const button=document.createElement('button');button.type='button';button.textContent=name;
      button.style.cssText='padding:8px;min-width:42px;background:#28394c;color:white;border:1px solid #536478;border-radius:5px';
      button.addEventListener('mousedown',e=>e.preventDefault());
      button.onclick=()=>{if(!send(value)) status.textContent='Not connected';else status.textContent='';};
      bar.append(button);
    }
    const modifier=document.createElement('select');
    for(const mode of ['Ctrl','Alt']){const o=document.createElement('option');o.textContent=mode;modifier.append(o);}
    const letter=document.createElement('select');
    for(const ch of 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'){const o=document.createElement('option');o.textContent=ch;letter.append(o);}
    const apply=document.createElement('button');apply.textContent='Send combination';
    apply.onclick=()=>{const ch=letter.value.toLowerCase();status.textContent=send(modifier.value==='Ctrl'?String.fromCharCode(ch.charCodeAt(0)-96):'\x1b'+ch)?'':'Not connected';};
    const status=document.createElement('span');status.setAttribute('role','status');
    bar.append(modifier,letter,apply,status);panel.append(bar);document.body.append(panel);
    toggle.onchange=()=>{bar.hidden=!toggle.checked;bar.style.display=toggle.checked?'flex':'none';};
    bar.style.display='none';
  });
})();
</script>"""

def enhance(html):
    if not re.search(r"<head(?:\s[^>]*)?>", html, re.I) or "WebSocket" not in html:
        raise ValueError("Unexpected ttyd frontend; refusing to install")
    if "Show extra keys" in html:
        raise ValueError("Frontend already enhanced")
    return re.sub(r"<head(?:\s[^>]*)?>", lambda m:m.group(0)+SCRIPT, html, count=1, flags=re.I)

if __name__ == "__main__":
    source, target = map(Path, sys.argv[1:])
    target.write_text(enhance(source.read_text()), encoding="utf-8")
