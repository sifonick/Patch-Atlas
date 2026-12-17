#!/usr/bin/env python3
"""Full-map review of the satellite screenshots: look over the whole stitched map, click the squares
that look wrong, and save them as the list of shots to take again.

    py -3 map_capture.py review --captures Exports\\chernarusplus\\captures

Opens a page in the browser (served from this PC only, http://127.0.0.1). The map is stitched from the
captures as it will be in the pack (aligned and brightness-matched), so what you see is what the
website will show. Each square is one screenshot. Squares the check flagged are coloured; the ones it
wants retaken start out selected. Click a square to select it or clear it, then Save: the selection
goes to qa/retake.txt (and qa/review.json with any notes), which `map_capture.py retake` uses.
"""
import json
import os
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO

import numpy as np
from PIL import Image

MAX_ZOOM = 7          # one zoom past the pack's (z6 is ~0.94 m a pixel on a 15 km map): full shot detail


def _read_list(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [l.strip() for l in f if l.strip()]


class Review:
    def __init__(self, cap, tiles=None, log=print, finish=False):
        self.cap = cap
        self.finish = finish              # the page offers "Save and continue", which ends the review
        self.qa = os.path.join(cap.folder, "qa")
        os.makedirs(self.qa, exist_ok=True)
        self.tiles = tiles                # optional built sat/ folder: used where it has the tile
        self.cache = os.path.join(self.qa, "review-tiles", cap._cache_key())
        self.lock = threading.Lock()
        self.log = log

    def state(self):
        cap = self.cap
        res = {}
        p = os.path.join(self.qa, "qa.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                res = json.load(f)
        review = {}
        p = os.path.join(self.qa, "review.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                review = json.load(f)
        selected = review.get("retake")
        if selected is None:
            selected = _read_list(os.path.join(self.qa, "retake.txt"))
        shots = [{"i": s["i"], "j": s["j"], "file": s["file"], "cell": s["cell"], "time": s.get("time", "")}
                 for s in cap.shots.values()]
        return {"world": cap.meta.get("world", ""), "size": cap.ground.size, "cellMetres": float(cap.meta["cellMetres"]),
                "maxZoom": MAX_ZOOM, "shots": shots, "flagged": res.get("flagged", {}),
                "checkRetake": res.get("retake", []), "checked": res.get("checked"), "missing": res.get("missing", []),
                "selected": selected, "notes": review.get("notes", {}), "saved": review.get("saved"),
                "finish": self.finish}

    def tile(self, z, x, y):
        n = 2 ** z
        if not (0 <= z <= MAX_ZOOM and 0 <= x < n and 0 <= y < n):
            return None
        if self.tiles:
            p = os.path.join(self.tiles, str(z), str(x), f"{y}.jpg")
            if os.path.exists(p):
                with open(p, "rb") as f:
                    return f.read()
        p = os.path.join(self.cache, str(z), str(x), f"{y}.jpg")
        if os.path.exists(p):
            with open(p, "rb") as f:
                return f.read()
        size = self.cap.ground.size
        span = size / n
        with self.lock:                   # Captures keeps one image cache: one render at a time
            img = self.cap.render(x * span, size - y * span, span / 256, 256, 256)
        buf = BytesIO()
        Image.fromarray(img).save(buf, "JPEG", quality=88)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(buf.getvalue())
        return buf.getvalue()

    def save(self, data):
        known = {s["file"] for s in self.cap.shots.values()}
        retake = sorted(f for f in data.get("retake", []) if f in known)
        notes = {k: str(v)[:500] for k, v in (data.get("notes") or {}).items() if k in known and str(v).strip()}
        import datetime
        saved = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        with open(os.path.join(self.qa, "review.json"), "w", encoding="utf-8") as f:
            json.dump({"retake": retake, "notes": notes, "saved": saved}, f, indent=1)
        with open(os.path.join(self.qa, "retake.txt"), "w", encoding="utf-8") as f:
            f.write("".join(n + "\n" for n in retake))
        self.log(f"Review: {len(retake)} shot(s) marked to retake (qa/retake.txt)")
        return {"ok": True, "count": len(retake), "saved": saved}


def handler_for(rv, stop=None):
    page = PAGE.encode("utf-8")

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store" if ctype.startswith(("application/json", "text/html")) else "max-age=3600")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/":
                return self._send(200, page, "text/html; charset=utf-8")
            if path == "/state.json":
                return self._send(200, json.dumps(rv.state()).encode(), "application/json")
            if path.startswith("/tile/"):
                try:
                    z, x, y = (int(v) for v in path[6:].replace(".jpg", "").split("/"))
                except ValueError:
                    return self._send(404, b"", "text/plain")
                data = rv.tile(z, x, y)
                return self._send(200, data, "image/jpeg") if data else self._send(404, b"", "text/plain")
            if path.startswith("/shot/"):
                name = os.path.basename(path[6:])
                p = os.path.join(rv.cap.folder, "shots", name)
                if name.endswith(".jpg") and os.path.exists(p):
                    with open(p, "rb") as f:
                        return self._send(200, f.read(), "image/jpeg")
            return self._send(404, b"", "text/plain")

        def do_POST(self):
            if self.path not in ("/save", "/done") or \
                    self.headers.get("Origin", "") not in ("", f"http://{self.headers.get('Host')}"):
                return self._send(403, b"", "text/plain")
            n = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(min(n, 2_000_000)) or b"{}")
            except ValueError:
                return self._send(400, b"", "text/plain")
            out = rv.save(data)
            self._send(200, json.dumps(out).encode(), "application/json")
            if self.path == "/done" and stop:
                threading.Thread(target=stop, daemon=True).start()
    return H


def serve(cap, tiles=None, port=0, open_browser=True, log=print, finish=False):
    """Serve the review page until Ctrl+C, or (finish) until the page's "Save and continue"."""
    rv = Review(cap, tiles, log, finish)
    srv = None
    srv = ThreadingHTTPServer(("127.0.0.1", port), handler_for(rv, stop=lambda: srv.shutdown()))
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    log(f"Review: {url}  ({'press Save and continue on the page when done' if finish else 'Ctrl+C here to stop'})")
    if open_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return rv


PAGE = r"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Satellite review</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
*{box-sizing:border-box}html,body{margin:0;height:100%;font:14px system-ui,sans-serif;background:#111;color:#eee}
#map{position:fixed;left:0;top:0;width:calc(100% - 320px);height:100%;display:block;cursor:crosshair;touch-action:none}
#side{position:fixed;right:0;top:0;bottom:0;width:320px;overflow:auto;padding:14px;background:#1b1b1b;border-left:1px solid #333}
h1{font-size:17px;margin:0 0 6px}p{margin:6px 0;color:#bbb}button{font:inherit;padding:6px 10px;margin:3px 3px 3px 0;border:1px solid #555;
background:#2a2a2a;color:#eee;border-radius:6px;cursor:pointer}button.primary{background:#fdb92e;color:#111;border-color:#fdb92e;font-weight:600}
label{display:block;margin:4px 0;color:#ccc}#info{min-height:70px;padding:8px;background:#222;border-radius:6px;margin:8px 0;white-space:pre-line}
#list{margin:6px 0;padding:0;list-style:none}#list li{padding:4px 6px;border-bottom:1px solid #2d2d2d;cursor:pointer}#list li:hover{background:#262626}
textarea{width:100%;font:inherit;background:#222;color:#eee;border:1px solid #444;border-radius:6px}.k{display:inline-block;width:12px;height:12px;margin-right:4px;vertical-align:-1px}
#status{color:#9c9;min-height:1.2em}
</style></head><body>
<canvas id="map"></canvas>
<div id="side">
<h1>Satellite review</h1>
<p id="summary">Loading…</p>
<p>Drag to move, scroll to zoom. Each square is one screenshot. <b>Click a square</b> to mark it for retaking (click again to clear).</p>
<label><input type="checkbox" id="gGrid" checked> Squares</label>
<label><input type="checkbox" id="gFlags" checked> Check results</label>
<p><span class="k" style="background:#e63c3c"></span>marked to retake &nbsp;<span class="k" style="background:#f5961e"></span>check: problem
&nbsp;<span class="k" style="background:#f0dc3c"></span>check: warning</p>
<div id="info">Hover a square to see it.</div>
<div id="noteBox" hidden><textarea id="note" rows="2" placeholder="Note for this square (optional)"></textarea></div>
<button class="primary" id="done" hidden>Save and continue</button><button class="primary" id="save">Save retake list</button><button id="flagged">Mark all problems</button><button id="clear">Clear all</button>
<p id="status"></p>
<h1 style="margin-top:12px">Marked (<span id="count">0</span>)</h1>
<ul id="list"></ul>
<p>After saving, run <code>map_capture.py retake</code>, then the capture again: it retakes just these.</p>
</div>
<script>
const cv=document.getElementById('map'),ctx=cv.getContext('2d');
let S=null,sel=new Set(),notes={},byIJ=new Map(),tiles=new Map(),dirty=false;
let view={cx:0,cz:0,ppm:0.05};   // world centre and pixels per metre
let hover=null,cur=null;
const dpr=()=>window.devicePixelRatio||1;
function resize(){cv.width=cv.clientWidth*dpr();cv.height=cv.clientHeight*dpr();draw();}
function w2s(x,z){return [(x-view.cx)*view.ppm*dpr()+cv.width/2,(view.cz-z)*view.ppm*dpr()+cv.height/2];}
function s2w(px,py){return [view.cx+(px*dpr()-cv.width/2)/(view.ppm*dpr()),view.cz-(py*dpr()-cv.height/2)/(view.ppm*dpr())];}
function tile(z,x,y){const k=z+'/'+x+'/'+y;let t=tiles.get(k);if(!t){t=new Image();t.onload=draw;t.src='/tile/'+k+'.jpg';tiles.set(k,t);}return t;}
function draw(){
 if(!S)return;ctx.fillStyle='#0d0d0d';ctx.fillRect(0,0,cv.width,cv.height);
 const size=S.size,want=Math.log2(view.ppm*dpr()*size/256);
 const z=Math.max(0,Math.min(S.maxZoom,Math.ceil(want-0.25))),n=2**z,span=size/n;
 const [wx0,wz1]=s2w(0,0),[wx1,wz0]=s2w(cv.clientWidth,cv.clientHeight);
 const tx0=Math.max(0,Math.floor(wx0/span)),tx1=Math.min(n-1,Math.floor(wx1/span));
 const ty0=Math.max(0,Math.floor((size-wz1)/span)),ty1=Math.min(n-1,Math.floor((size-wz0)/span));
 for(let x=tx0;x<=tx1;x++)for(let y=ty0;y<=ty1;y++){
  const [px,py]=w2s(x*span,size-y*span),sz=span*view.ppm*dpr()+0.5;
  // a coarser tile underneath while this one loads
  const t=tile(z,x,y);
  if(t.complete&&t.naturalWidth)ctx.drawImage(t,px,py,sz,sz);
  else if(z>0){const pz=z-1,p=tile(pz,x>>1,y>>1);if(p.complete&&p.naturalWidth)ctx.drawImage(p,(x&1)*128,(y&1)*128,128,128,px,py,sz,sz);}
 }
 const cell=S.cellMetres,showG=gGrid.checked,showF=gFlags.checked;
 ctx.lineWidth=Math.max(1,dpr());
 for(const s of S.shots){
  const [x0,z0,x1,z1]=s.cell,[px,py]=w2s(x0,z1),[qx,qy]=w2s(x1,z0);
  if(qx<0||qy<0||px>cv.width||py>cv.height)continue;
  const f=S.flagged[s.file],isSel=sel.has(s.file);
  if(showF&&f){const bad=S.checkRetake.includes(s.file);ctx.fillStyle=bad?'rgba(245,150,30,.28)':'rgba(240,220,60,.22)';ctx.fillRect(px,py,qx-px,qy-py);}
  if(isSel){ctx.fillStyle='rgba(230,60,60,.30)';ctx.fillRect(px,py,qx-px,qy-py);ctx.strokeStyle='#e63c3c';ctx.lineWidth=3*dpr();ctx.strokeRect(px+1,py+1,qx-px-2,qy-py-2);ctx.lineWidth=Math.max(1,dpr());}
  else if(showG&&(qx-px)>12){ctx.strokeStyle='rgba(255,255,255,.18)';ctx.strokeRect(px,py,qx-px,qy-py);}
  if(hover===s){ctx.strokeStyle='#fff';ctx.lineWidth=2*dpr();ctx.strokeRect(px,py,qx-px,qy-py);ctx.lineWidth=Math.max(1,dpr());}
 }
 for(const m of S.missing){const [x0,z0]=[m[0]*cell,m[1]*cell],[px,py]=w2s(x0,z0+cell),[qx,qy]=w2s(x0+cell,z0);ctx.fillStyle='rgba(0,0,0,.7)';ctx.fillRect(px,py,qx-px,qy-py);}
}
function at(ev){const r=cv.getBoundingClientRect(),[x,z]=s2w(ev.clientX-r.left,ev.clientY-r.top);
 const c=S.cellMetres;return byIJ.get(Math.floor(x/c)+','+Math.floor(z/c))||null;}
function describe(s){if(!s)return 'Hover a square to see it.';const f=S.flagged[s.file];
 let t=s.file+'  (x '+s.cell[0]+'–'+s.cell[2]+', z '+s.cell[1]+'–'+s.cell[3]+')\ntaken '+(s.time||'?').replace('T',' ').slice(0,19);
 if(f)for(const [k,v] of Object.entries(f.issues))t+='\n'+k+': '+v;
 t+=sel.has(s.file)?'\n— marked to retake':'';return t;}
function refresh(){document.getElementById('count').textContent=sel.size;
 const ul=document.getElementById('list');ul.innerHTML='';
 for(const f of [...sel].sort()){const li=document.createElement('li');const s=S.shots.find(q=>q.file===f);
  li.textContent=f+(notes[f]?' — '+notes[f]:'');li.onclick=()=>{view.cx=(s.cell[0]+s.cell[2])/2;view.cz=(s.cell[1]+s.cell[3])/2;view.ppm=Math.max(view.ppm,0.6);cur=s;showNote();draw();};ul.appendChild(li);}
 document.getElementById('info').textContent=describe(hover||cur);draw();}
function showNote(){const b=document.getElementById('noteBox');b.hidden=!(cur&&sel.has(cur.file));if(!b.hidden)note.value=notes[cur.file]||'';}
function mark(f,on){if(on)sel.add(f);else{sel.delete(f);delete notes[f];}dirty=true;status('Not saved yet.');refresh();}
function status(t,ok){const e=document.getElementById('status');e.textContent=t;e.style.color=ok?'#9c9':'#fc8';}
let drag=null;
cv.addEventListener('pointerdown',e=>{cv.setPointerCapture(e.pointerId);drag={x:e.clientX,y:e.clientY,cx:view.cx,cz:view.cz,moved:false};});
cv.addEventListener('pointermove',e=>{if(drag){const dx=e.clientX-drag.x,dy=e.clientY-drag.y;if(Math.abs(dx)+Math.abs(dy)>4)drag.moved=true;
  if(drag.moved){view.cx=drag.cx-dx/view.ppm;view.cz=drag.cz+dy/view.ppm;draw();}return;}
 const s=at(e);if(s!==hover){hover=s;document.getElementById('info').textContent=describe(hover||cur);draw();}});
cv.addEventListener('pointerup',e=>{if(drag&&!drag.moved){const s=at(e);if(s){cur=s;mark(s.file,!sel.has(s.file));showNote();}}drag=null;});
cv.addEventListener('pointerleave',()=>{hover=null;draw();});
cv.addEventListener('wheel',e=>{e.preventDefault();const r=cv.getBoundingClientRect(),[x,z]=s2w(e.clientX-r.left,e.clientY-r.top);
 const k=Math.exp(-e.deltaY*0.0015);const max=4,min=Math.min(cv.clientWidth,cv.clientHeight)/S.size/2;
 view.ppm=Math.min(max,Math.max(min,view.ppm*k));const [x2,z2]=s2w(e.clientX-r.left,e.clientY-r.top);view.cx+=x-x2;view.cz+=z-z2;draw();},{passive:false});
note.addEventListener('input',()=>{if(cur){notes[cur.file]=note.value;dirty=true;status('Not saved yet.');refresh();}});
gGrid.onchange=gFlags.onchange=draw;
document.getElementById('flagged').onclick=()=>{for(const f of S.checkRetake)sel.add(f);dirty=true;status('Not saved yet.');refresh();};
document.getElementById('clear').onclick=()=>{if(sel.size&&!confirm('Clear all '+sel.size+' marked squares?'))return;sel.clear();notes={};dirty=true;status('Not saved yet.');refresh();};
document.getElementById('save').onclick=async()=>{const r=await fetch('/save',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({retake:[...sel],notes})});
 if(r.ok){const j=await r.json();dirty=false;status('Saved: '+j.count+' square(s) to retake.',true);}else status('Could not save ('+r.status+').');};
document.getElementById('done').onclick=async()=>{const r=await fetch('/done',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({retake:[...sel],notes})});
 if(r.ok){const j=await r.json();dirty=false;status('Saved: '+j.count+' square(s) to retake. The export carries on; you can close this page.',true);document.getElementById('done').disabled=true;}else status('Could not save ('+r.status+').');};
window.addEventListener('beforeunload',e=>{if(dirty){e.preventDefault();e.returnValue='';}});
window.addEventListener('resize',resize);
fetch('/state.json').then(r=>r.json()).then(j=>{S=j;for(const s of S.shots)byIJ.set(s.i+','+s.j,s);
 sel=new Set(S.selected);if(S.finish){document.getElementById('done').hidden=false;document.getElementById('save').className='';}notes=S.notes||{};view.cx=view.cz=S.size/2;view.ppm=Math.min(cv.clientWidth,cv.clientHeight)/S.size*0.95;
 const nf=Object.keys(S.flagged).length;
 document.getElementById('summary').textContent=S.world+': '+S.shots.length+' screenshots. '+(S.checked?('Check ('+S.checked.replace('T',' ').slice(0,16)+'): '+S.checkRetake.length+' to retake, '+(nf-S.checkRetake.length)+' warnings, '+S.missing.length+' missing.'):'Not checked yet (run map_capture.py check).')+(S.saved?' Last saved '+S.saved.replace('T',' ').slice(0,16)+'.':'');
 status(S.saved?'':'Not saved yet.',!!S.saved);resize();refresh();});
</script></body></html>"""
