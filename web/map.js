'use strict';
const $ = id => document.getElementById(id);
const canvas = $('map'), ctx = canvas.getContext('2d');
const size = 256, limit = 85.05112878;
let info, z = 0, center = [0.5, 0.5], nav = {track: [], waypoints: [], fix: null};
let drag = null, frame = false, width = 1, height = 1, waypointSignature = null;
const cache = new Map();
const clamp = (n, a, b) => Math.max(a, Math.min(b, n));
const wrap = n => ((n % 1) + 1) % 1;
function project(lat, lon) {
  const r = clamp(lat, -limit, limit) * Math.PI / 180;
  return [(lon + 180) / 360, clamp((1 - Math.asinh(Math.tan(r)) / Math.PI) / 2, 0, 1)];
}
function world() { return size * 2 ** z; }
function screen(lat, lon) {
  const p = project(lat, lon), dx = wrap(p[0] - center[0] + .5) - .5;
  return [width / 2 + dx * world(), height / 2 + (p[1] - center[1]) * world()];
}
function schedule() { if (!frame) { frame = true; requestAnimationFrame(() => { frame = false; draw(); }); } }
function tile(x, y) {
  const n = 2 ** z, key = `${z}/${((x % n) + n) % n}/${y}`;
  if (cache.has(key)) { const value = cache.get(key); cache.delete(key); cache.set(key, value); return value; }
  if ([...cache.values()].filter(t => t.state === 'loading').length >= 24) return {state: 'loading'};
  const entry = {image: new Image(), state: 'loading'};
  const timeout = setTimeout(() => { entry.image.onload = entry.image.onerror = null; entry.image.removeAttribute('src'); entry.state = 'missing'; schedule(); }, 10000);
  entry.image.onload = () => { clearTimeout(timeout); entry.state = 'ready'; schedule(); };
  entry.image.onerror = () => { clearTimeout(timeout); entry.state = 'missing'; schedule(); };
  cache.set(key, entry);
  entry.image.src = '/tiles/' + key;
  return entry;
}
function marker(lat, lon, color, label) {
  const [x,y] = screen(lat, lon);
  ctx.beginPath(); ctx.arc(x,y,6,0,Math.PI*2); ctx.fillStyle=color; ctx.fill(); ctx.strokeStyle='#10171c'; ctx.lineWidth=2; ctx.stroke();
  if (label) { ctx.font='13px system-ui'; ctx.lineWidth=3; ctx.strokeStyle='#10171c'; ctx.strokeText(label,x+10,y-8); ctx.fillStyle='#fff'; ctx.fillText(label,x+10,y-8); }
}
function draw() {
  if (!info) return;
  ctx.fillStyle='#26343b'; ctx.fillRect(0,0,width,height);
  const n=2**z, left=center[0]*world()-width/2, top=center[1]*world()-height/2;
  let missing=0, loading=0;
  if (!info.blank) for(let y=Math.max(0,Math.floor(top/size));y<=Math.min(n-1,Math.floor((top+height)/size));y++) {
    for(let x=Math.floor(left/size);x<=Math.floor((left+width)/size);x++) {
      const t=tile(x,y), px=x*size-left, py=y*size-top;
      if(t.state==='ready') ctx.drawImage(t.image,px,py,size,size);
      else { ctx.strokeStyle='#43535b'; ctx.strokeRect(px,py,size,size); if(t.state==='missing') missing++; else loading++; }
    }
  }
  // Keep visible tiles plus a bounded recent cache; avoid evicting in-flight requests.
  for(const [key,t] of cache) { if(cache.size<=128) break; if(t.state!=='loading') cache.delete(key); }
  $('coverage').textContent=info.blank?'No map archive loaded; overlays only.':missing?`${missing} visible tile(s) unavailable in this archive.`:loading?'Loading local tiles…':'Local tiles available.';
  ctx.strokeStyle='#00d5ff'; ctx.lineWidth=3; ctx.beginPath();
  let prev=null;
  for(const [lon,lat,seg] of nav.track) {
    const [x,y]=screen(lat,lon);
    if(!prev || prev.seg!==seg || Math.abs(x-prev.x)>world()/2) ctx.moveTo(x,y); else ctx.lineTo(x,y);
    prev={seg,x};
  }
  ctx.stroke();
  for(const p of nav.waypoints) marker(p.lat,p.lon,'#ffc05c',p.name);
  if(nav.fix) marker(nav.fix.lat,nav.fix.lon,'#71f3ad','GPS');
  $('zoom').textContent=`Zoom ${z}`; $('minus').disabled=z<=info.minzoom; $('plus').disabled=z>=info.maxzoom;
}
function resize() {
  const rect=canvas.getBoundingClientRect(), dpr=Math.min(2,window.devicePixelRatio||1);
  width=Math.min(2048,Math.max(1,rect.width)); height=Math.min(1536,Math.max(1,rect.height));
  canvas.width=Math.round(width*dpr); canvas.height=Math.round(height*dpr); ctx.setTransform(dpr,0,0,dpr,0,0); schedule();
}
function move(dx,dy) { center=[wrap(center[0]-dx/world()),clamp(center[1]-dy/world(),0,1)]; schedule(); }
function zoom(delta) { if(info) { z=clamp(z+delta,info.minzoom,info.maxzoom); schedule(); } }
function go(lat,lon) { center=project(lat,lon); schedule(); }
$('plus').onclick=()=>zoom(1); $('minus').onclick=()=>zoom(-1);
$('home').onclick=()=>{if(info){z=info.center[2];go(info.center[0],info.center[1]);}};
$('locate').onclick=()=>{if(nav.fix)go(nav.fix.lat,nav.fix.lon);};
canvas.addEventListener('pointerdown',e=>{if(e.button!==0||!info)return;drag={id:e.pointerId,x:e.clientX,y:e.clientY};canvas.setPointerCapture(e.pointerId);});
canvas.addEventListener('pointermove',e=>{if(!drag||drag.id!==e.pointerId)return;move(e.clientX-drag.x,e.clientY-drag.y);drag.x=e.clientX;drag.y=e.clientY;});
for(const event of ['pointerup','pointercancel','lostpointercapture']) canvas.addEventListener(event,e=>{if(drag&&drag.id===e.pointerId)drag=null;});
canvas.addEventListener('wheel',e=>{e.preventDefault();zoom(e.deltaY<0?1:-1);},{passive:false});
canvas.addEventListener('keydown',e=>{const moves={ArrowLeft:[80,0],ArrowRight:[-80,0],ArrowUp:[0,80],ArrowDown:[0,-80]};if(moves[e.key]){e.preventDefault();move(...moves[e.key]);}else if(['+','=','-'].includes(e.key)){e.preventDefault();zoom(e.key==='-'?-1:1);}});
async function get(path) { const r=await fetch(path,{cache:'no-store',signal:AbortSignal.timeout(10000)});if(!r.ok)throw Error('Local data unavailable');return r.json(); }
async function refresh() {
  try {
    nav=await get('/api/navigation');
    $('status').textContent=nav.fix?'GPS fix available':nav.gps_enabled?'Waiting for GPS fix':'GPS disabled; local data only';
    const list=$('waypoints'), signature=JSON.stringify(nav.waypoints);
    if (signature !== waypointSignature) {
      waypointSignature=signature;list.replaceChildren();
      for(const p of nav.waypoints){const li=document.createElement('li'), b=document.createElement('button');b.textContent=p.name;b.onclick=()=>go(p.lat,p.lon);li.append(b);list.append(li);}
    }
    document.dispatchEvent(new CustomEvent('outpost-navigation', {detail:nav}));
  } catch { nav={track:[],waypoints:[],fix:null};$('status').textContent='Navigation data unavailable';$('waypoints').replaceChildren();waypointSignature=null;document.dispatchEvent(new CustomEvent('outpost-navigation', {detail:null})); }
  $('locate').disabled=!nav.fix;schedule();setTimeout(refresh,2000);
}
(async()=>{try{info=await get('/api/map');z=info.center[2];center=project(info.center[0],info.center[1]);$('attribution').textContent=info.attribution;resize();new ResizeObserver(resize).observe(canvas);refresh();}catch{$('status').textContent='Could not open local map';}})();
