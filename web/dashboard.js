'use strict';
(() => {
  const el = id => document.getElementById(id);
  let token = null, state = null, busy = false;
  const num = (v, digits=0) => typeof v === 'number' && Number.isFinite(v) ? v.toFixed(digits) : 'Unknown';
  function controls() {
    el('start-record').disabled = !token || busy || !state?.gps_enabled || state.recording;
    el('stop-record').disabled = !token || busy || !state || !(state.recording || state.unsaved || state.recording_error);
    el('save-waypoint').disabled = !token || busy || !state || state.waypoint_error;
    el('use-fix').disabled = !state?.fix || busy;
    for (const b of document.querySelectorAll('#waypoints .remove')) b.disabled = !token || busy;
  }
  async function mutate(path, data) {
    if (!token || busy) return;
    busy = true; controls(); el('operation').textContent = 'Saving locally…';
    try {
      const r = await fetch(path, {method:'POST', headers:{'Content-Type':'application/json','X-Outpost-Token':token},body:JSON.stringify(data),signal:AbortSignal.timeout(10000)});
      if (!r.ok) throw Error(await r.text());
      el('operation').textContent = 'Saved. Waiting for refreshed status.';
      // Prevent stale controls from repeating a completed mutation before polling.
      state = null;
      return true;
    } catch(e) { el('operation').textContent = 'Operation not confirmed: ' + e.message; return false; }
    finally { busy = false; controls(); }
  }
  document.addEventListener('outpost-navigation', e => {
    state = e.detail;
    const g = state?.gps || {}, h = state?.health || {}, t = state?.summary || {};
    el('receiver').textContent = !state?'Unknown':!state.gps_enabled?'Disabled':g.ok?'Connected':'Unavailable';
    el('fix-detail').textContent = state?.fix ? `${num(state.fix.lat,6)}, ${num(state.fix.lon,6)}` : 'No current map position';
    el('satellites').textContent = num(g.sats);
    el('accuracy').textContent = `Estimated accuracy: ${num(g.acc_m,1)} m`;
    el('distance').textContent = typeof t.km==='number'?`${num(t.km,2)} km`:'Unknown';
    el('point-count').textContent = `${num(t.n)} points`;
    el('storage').textContent = typeof h.disk_free_bytes==='number'?`${num(h.disk_free_bytes/1073741824,1)} GiB free`:'Unknown';
    el('uptime').textContent = `Session: ${num(h.uptime_s)} s · Load: ${num(h.load_1m,2)}`;
    el('record-state').textContent = !state?'Status unavailable':state.recording_error || (state.recording?'Recording requested; valid fixes only':'Not recording') + (state.unsaved?' · Unsaved points':'');
    el('motion').textContent = `Speed: ${num(g.speed_kmh,1)} km/h · HDOP: ${num(g.hdop,1)} · Altitude: ${num(g.alt,1)} m`;
    const systems = el('systems'); systems.replaceChildren();
    for (const [name, values] of Object.entries(g.systems || {})) { const li=document.createElement('li');li.textContent=`${name}: ${num(values.used)} used / ${num(values.seen)} seen`;systems.append(li); }
    if (!systems.children.length) { const li=document.createElement('li');li.textContent='No satellite system data';systems.append(li); }
    if (state?.waypoint_error) el('operation').textContent='Waypoint file unavailable; no changes allowed.';
    const rows = el('waypoints').children;
    for (const [i,p] of (state?.waypoints || []).entries()) {
      if (rows[i]?.querySelector('.remove')) continue;
      const b=document.createElement('button');b.className='remove';b.textContent='Remove';b.setAttribute('aria-label',`Remove ${p.name}`);b.onclick=()=>{if(confirm(`Remove waypoint ${p.name}?`))mutate('/api/waypoint',{name:p.name});};rows[i]?.append(b);
    }
    controls();
  });
  el('start-record').onclick=()=>mutate('/api/recording',{enabled:true});
  el('stop-record').onclick=()=>mutate('/api/recording',{enabled:false});
  el('use-fix').onclick=()=>{if(state?.fix){el('wp-lat').value=state.fix.lat;el('wp-lon').value=state.fix.lon;}};
  el('waypoint-form').onsubmit=async e=>{e.preventDefault();const data={name:el('wp-name').value,lat:el('wp-lat').valueAsNumber,lon:el('wp-lon').valueAsNumber};if(await mutate('/api/waypoint',data))el('waypoint-form').reset();};
  (async()=>{try{const r=await fetch('/api/session',{cache:'no-store',signal:AbortSignal.timeout(10000)});if(!r.ok)throw Error();token=(await r.json()).token;controls();}catch{el('operation').textContent='Local session unavailable; editing disabled.';}})();
})();
