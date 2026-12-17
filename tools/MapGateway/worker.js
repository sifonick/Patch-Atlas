// pa-map-session-gateway: the Cloudflare Worker behind nasdara.patch-atlas.com.
// Serves the private team imagery (Nasdara, and the satellite of map packs installed from the website)
// to signed-in team members only. Deploy: see README.md in this folder.
//
// Changes from the version deployed on 17 Dec 2026:
//  - errors are logged (console.error, visible in the Worker's Logs) instead of being swallowed, so a 503
//    can be traced; the response to the browser is unchanged (503, retry-after 10, no details).
//  - GET /_health/imagery/<map key>: says whether the map's current satellite version can be served
//    (registry, index and data files all readable). No sign-in needed, no imagery or file names in the
//    answer. The map pack install waits on it before telling the website it's done.
const encoder=new TextEncoder(), dec=new TextDecoder();
const host='nasdara.patch-atlas.com', origin='https://patch-atlas.com', purpose='nasdara';
const teams=new Set(['1795083232645x770917579989718800','1797035609191x311392028720103400']);
const files=new Set(['nasdara.html','nasdara-v1-index.json','nasdara-v1-0.bin','nasdara-v1-1.bin','nasdara-v1-2.bin']);
const ids=/^\d{13}x\d{14,20}$/;
const sessionCookie='__Host-PA_Nasdara';
const base64=b=>btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
const bytes=s=>Uint8Array.from(atob(s.replace(/-/g,'+').replace(/_/g,'/')),c=>c.charCodeAt(0));
const now=()=>Math.floor(Date.now()/1000);
const baseHeaders={'cache-control':'private, no-store','referrer-policy':'no-referrer','x-content-type-options':'nosniff','x-frame-options':'DENY','x-robots-tag':'noindex, nofollow','cross-origin-resource-policy':'same-origin','content-security-policy':"default-src 'none'; connect-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"};
function out(status,body=null,headers={}) {return new Response(body,{status,headers:{...baseHeaders,...headers}});}
function toPA(){return out(303,null,{location:origin+'/nasdara_team'});}
function json(d){return out(200,JSON.stringify(d),{'content-type':'application/json'});}
async function key(secret){return crypto.subtle.importKey('raw',encoder.encode(secret),{name:'HMAC',hash:'SHA-256'},false,['sign','verify']);}
async function sign(d,secret){const p=base64(encoder.encode(JSON.stringify(d)));return p+'.'+base64(await crypto.subtle.sign('HMAC',await key(secret),encoder.encode(p)));}
async function verify(t,secret,kind){
 if(typeof t!=='string'||t.length>900||!/^[\w-]+\.[\w-]+$/.test(t))return null;
 try{const [p,s]=t.split('.');
 if(!await crypto.subtle.verify('HMAC',await key(secret),bytes(s),encoder.encode(p)))return null;
 const d=JSON.parse(dec.decode(bytes(p)));
 return d.kind===kind&&d.aud===purpose&&ids.test(d.sub)&&teams.has(d.team)&&Number.isSafeInteger(d.exp)&&d.exp>now()&&d.exp-now()<=(kind==='grant'?60:600)&&/^[0-9a-f-]{36}$/.test(d.nonce)?d:null;
 }catch{return null;}
}
async function hasServerKey(authorization,secret){
 if(typeof authorization!=='string'||authorization.length>128)return false;
 const k=await key(secret);
 const a=await crypto.subtle.sign('HMAC',k,encoder.encode('Bearer '+secret));
 return crypto.subtle.verify('HMAC',k,a,encoder.encode(authorization));
}
async function boundedText(r,max){
 let n=0;const reader=r.body?.getReader();if(!reader)throw Error('missing');
 const d=new TextDecoder();let body='';
 try{for(;;){const x=await reader.read();if(x.done)break;n+=x.value.byteLength;if(n>max){await reader.cancel();throw Error('size');}body+=d.decode(x.value,{stream:true});}return body+d.decode();}finally{reader.releaseLock();}
}
function parseRange(h,size) {
 if(!h)return null;
 const m=/^bytes=(\d{1,12})-(\d{1,12})$/.exec(h);
 if(!m)return false;
 const a=Number(m[1]), b=Number(m[2]);return b>=a&&b<size&&b-a<20_000_000?{offset:a,length:b-a+1}:false;
}
/* ===== CONTENT COMPLIANCE POLICY =====
 The Patch Atlas owner dashboard (Bubble) pushes the policy to POST /_policy after every change, signed with the
 same server key as /_grant. It is stored in the GRANTS bucket and read back here (cached 15 s per isolate).
 Fail closed: no policy, an unreadable policy, safe mode, or a dataset whose Private switch is off = nothing served.
 Sessions issued before revoke_before (set when safe mode turns on) are refused even after safe mode turns off. */
const POLICY_KEY='policy/compliance.json', POLICY_TTL=15_000, SESSION_LIFE=600;
const datasetKey=/^[a-z0-9][a-z0-9._-]{0,63}$/;
let policyTask=null, policyUntil=0;
function cleanPolicy(p){
 if(!p||typeof p!=='object'||!Number.isSafeInteger(p.revision)||p.revision<0||typeof p.safe_mode!=='boolean'||!p.datasets||typeof p.datasets!=='object'||Array.isArray(p.datasets))return null;
 const c={revision:p.revision,safe_mode:p.safe_mode,revoke_before:Number.isSafeInteger(p.revoke_before)&&p.revoke_before>0?p.revoke_before:0,datasets:{}};
 for(const k of Object.keys(p.datasets).slice(0,64)){if(!datasetKey.test(k))continue;const v=p.datasets[k];c.datasets[k]={private:v?.private===true,locked:v?.locked===true};}
 return c;
}
function getPolicy(env,fresh=false){
 if(!fresh&&policyTask&&Date.now()<policyUntil)return policyTask;
 const t=env.GRANTS.get(POLICY_KEY).then(o=>o?o.json():null).then(cleanPolicy).catch(e=>{logError('policy read',e);return null;});
 policyTask=t;policyUntil=Date.now()+POLICY_TTL;return t;
}
function datasetOn(p,k){if(!p||p.safe_mode)return false;const d=Object.hasOwn(p.datasets,k)?p.datasets[k]:null;return !!d&&d.private===true&&d.locked!==true;}
function sessionLive(p,s){return !!p&&!p.safe_mode&&(s.exp-SESSION_LIFE)>p.revoke_before;}
/* which registered dataset a team asset belongs to; null = not a registered dataset (roads, buildings, bridges, manifest) */
function datasetFor(l){
 if(/^maps\/atlas\/tiles\/nasdara\/(?:sat|topo)\//.test(l)||/^maps\/nasdara\/imagery\//.test(l))return ['nasdara.imagery.2d'];
 if(/^maps\/nasdara\/elevation\/hillshade\//.test(l))return ['nasdara.hillshade','nasdara.terrain.3d'];
 if(/^maps\/nasdara\/elevation\//.test(l))return ['nasdara.terrain.3d'];
 if(/^photos\//.test(l))return ['objectfinder.images'];
 return null;
}
const denied=(status=403)=>out(status,null,{'x-pa-denied':'policy'});
/* Errors go to the Worker's logs (Workers & Pages > pa-map-session-gateway > Logs); never to the browser. */
function logError(where,e){try{console.error('[gateway] '+where+': '+(e&&e.stack?e.stack:String(e)));}catch{}}
/* ===== PRIVATE MAP IMAGERY (other maps) =====
 Map packs installed from the website keep their satellite tiles here, never in the public GitHub repo.
 MAP bucket: imagery/registry.json = {maps:{<key>:{maxZoom,dataset,version,bins,publicBase,layers}}},
 imagery/<key>/sat-v<version>-index.json = {"z/x/y":[bin,offset,length]}, imagery/<key>/sat-v<version>-<bin>.bin.
 A map's tiles are served only while its dataset (default <key>.imagery.2d) has Private on and is not locked.
 The map's other tile layers (topo, roads, buildings ...) stay public: requests for them here are redirected to
 publicBase (the public atlas folder of the install commit), so the map page can use this host as its one tile base. */
const publicBaseOk=/^https:\/\/(?:cdn\.jsdelivr\.net\/gh\/sifonick\/[A-Za-z0-9._-]+@[0-9a-f]{7,40}\/|sifonick\.github\.io\/[A-Za-z0-9._-]+\/|raw\.githubusercontent\.com\/sifonick\/[A-Za-z0-9._-]+\/[0-9a-f]{7,40}\/)maps\/atlas\/$/;
function cleanLayers(L,k){
 const c={};if(!L||typeof L!=='object'||Array.isArray(L))return c;
 for(const n of Object.keys(L).slice(0,16)){
  const v=L[n];if(!/^[a-z][a-z0-9_]{0,23}$/.test(n)||n==='sat'||n==='privateSat'||!v||typeof v!=='object')continue;
  const t=typeof v.tileTemplate==='string'?v.tileTemplate:'';
  if(!t.startsWith('tiles/'+k+'/')||!/^tiles\/[a-z0-9_-]+\/[a-z0-9_-]+\/\{z\}\/\{x\}\/\{y\}\.(?:jpg|png|webp)$/.test(t))continue;
  c[n]={tileTemplate:t};
  for(const f of ['maxZoom','minZoom','tileSize'])if(Number.isSafeInteger(v[f])&&v[f]>=0&&v[f]<=4096)c[n][f]=v[f];
 }
 return c;
}
const mapKey=/^[a-z0-9][a-z0-9_-]{0,63}$/;
let registryTask=null, registryUntil=0;
function cleanRegistry(r){
 const c={maps:{}};if(!r||typeof r!=='object'||!r.maps||typeof r.maps!=='object'||Array.isArray(r.maps))return c;
 for(const k of Object.keys(r.maps).slice(0,64)){
  if(!mapKey.test(k)||k==='nasdara')continue;const v=r.maps[k]&&typeof r.maps[k]==='object'?r.maps[k]:{};
  c.maps[k]={maxZoom:Number.isSafeInteger(v.maxZoom)&&v.maxZoom>=0&&v.maxZoom<=8?v.maxZoom:6,
   dataset:typeof v.dataset==='string'&&datasetKey.test(v.dataset)?v.dataset:k+'.imagery.2d',
   version:Number.isSafeInteger(v.version)&&v.version>0?v.version:1,
   bins:Number.isSafeInteger(v.bins)&&v.bins>0&&v.bins<=256?v.bins:1,
   publicBase:typeof v.publicBase==='string'&&publicBaseOk.test(v.publicBase)?v.publicBase:'',
   layers:cleanLayers(v.layers,k)};
 }
 return c;
}
function getRegistry(env,fresh=false){
 if(!fresh&&registryTask&&Date.now()<registryUntil)return registryTask;
 const t=env.MAP.get('imagery/registry.json').then(o=>o?o.json():null).then(cleanRegistry).catch(e=>{logError('registry read',e);return {maps:{}};});
 registryTask=t;registryUntil=Date.now()+30_000;return t;
}
const imageryIndex=new Map();
function getImageryIndex(env,k,ver){
 const id=k+'@'+ver;let t=imageryIndex.get(id);if(t)return t;
 t=env.MAP.get('imagery/'+k+'/sat-v'+ver+'-index.json').then(o=>{if(!o)throw Error('Imagery index missing: '+id);return o.json();});
 imageryIndex.set(id,t);t.catch(e=>{logError('imagery index '+id,e);imageryIndex.delete(id);});
 if(imageryIndex.size>32)imageryIndex.delete(imageryIndex.keys().next().value);
 return t;
}
function anyImageryOn(p,reg){return datasetOn(p,'nasdara.imagery.2d')||Object.values(reg.maps).some(m=>datasetOn(p,m.dataset));}
/* GET /_health/imagery/<key>: can the map's current satellite version be served? Reads the registry fresh
 (this isolate's cache is updated too), the index, and checks every data file is there and big enough for
 the tiles the index points into. Says nothing about who may see the tiles (that is the policy's job). */
async function imageryHealth(env,k){
 const reg=await getRegistry(env,true),e=Object.hasOwn(reg.maps,k)?reg.maps[k]:null;
 if(!e)return out(404,JSON.stringify({key:k,ready:false,reason:'not registered'}),{'content-type':'application/json'});
 const res={key:k,version:e.version,maxZoom:e.maxZoom,ready:false};
 try{
  imageryIndex.delete(k+'@'+e.version);
  const j=await getImageryIndex(env,k,e.version),need=new Array(e.bins).fill(0);let tiles=0;
  for(const v of Object.values(j)){if(!Array.isArray(v)||!(v[0]>=0&&v[0]<e.bins))throw Error('index entry outside the data files');need[v[0]]=Math.max(need[v[0]],v[1]+v[2]);tiles++;}
  for(let b=0;b<e.bins;b++){
   const o=await env.MAP.head('imagery/'+k+'/sat-v'+e.version+'-'+b+'.bin');
   if(!o)throw Error('data file '+b+' missing');
   if(o.size<need[b])throw Error('data file '+b+' is '+o.size+' bytes, the index needs '+need[b]);
  }
  res.tiles=tiles;res.ready=true;
  return out(200,JSON.stringify(res),{'content-type':'application/json'});
 }catch(err){
  logError('health '+k+'@'+e.version,err);
  return out(503,JSON.stringify(res),{'content-type':'application/json','retry-after':'10'});
 }
}

export default {async fetch(req,env){
 try{
  const url=new URL(req.url), path=url.pathname;
  if(url.protocol!=='https:'||url.hostname!==host||!env.PA_HANDOFF_KEY||env.PA_HANDOFF_KEY.length<43||!env.PA_SIGN_KEY||env.PA_SIGN_KEY.length<43||!env.MAP||!env.GRANTS)return out(404);
  {const h=/^\/_health\/imagery\/([a-z0-9][a-z0-9_-]{0,63})$/.exec(path);
   if(h){if(req.method!=='GET')return out(405);if(h[1]==='nasdara')return out(404);return await imageryHealth(env,h[1]);}}
  if(path==='/_grant'){
   if(req.method!=='POST'||req.headers.has('Origin')||!await hasServerKey(req.headers.get('Authorization'),env.PA_HANDOFF_KEY))return out(403);
   const d=JSON.parse(await boundedText(req,768));
   if(!ids.test(d.user_id)||!teams.has(d.team_id)||d.active!==true)return out(403);
   if(!datasetOn(await getPolicy(env,true),'nasdara.imagery.2d'))return denied();
   const t={kind:'grant',aud:purpose,sub:d.user_id,team:d.team_id,nonce:crypto.randomUUID(),exp:now()+60};
   return json({grant:await sign(t,env.PA_SIGN_KEY),expires_at:t.exp});
  }

  if(path==='/_policy'){
   if(req.method!=='POST'||req.headers.has('Origin')||!await hasServerKey(req.headers.get('Authorization'),env.PA_HANDOFF_KEY))return out(403);
   const p=cleanPolicy(JSON.parse(await boundedText(req,8000)));
   if(!p)return out(400);
   const cur=await getPolicy(env,true);
   if(cur&&p.revision<cur.revision)return out(409,JSON.stringify({revision:cur.revision}),{'content-type':'application/json'});
   if(p.safe_mode)p.revoke_before=Math.max(p.revoke_before,cur?.revoke_before??0,now());
   else p.revoke_before=Math.max(p.revoke_before,cur?.revoke_before??0);
   p.updated_at=now();
   await env.GRANTS.put(POLICY_KEY,JSON.stringify(p),{httpMetadata:{contentType:'application/json'}});
   policyTask=Promise.resolve(p);policyUntil=Date.now()+POLICY_TTL;
   return json({ok:true,revision:p.revision,safe_mode:p.safe_mode,revoke_before:p.revoke_before});
  }

  if(path==='/_team/session'||path.startsWith('/_team/assets/')){
   return await teamRoute(req,env,url);
  }
  if(path==='/_enter'){
   if(req.method!=='POST'||req.headers.get('Origin')!==origin||!(req.headers.get('content-type')??'').startsWith('application/x-www-form-urlencoded'))return out(403);
   const grant=await verify(new URLSearchParams(await boundedText(req,1000)).get('grant'),env.PA_SIGN_KEY,'grant');
   if(!grant)return out(403);
   if(!datasetOn(await getPolicy(env),'nasdara.imagery.2d'))return denied();
   const used=await env.GRANTS.put('redeemed/'+grant.nonce,'1',{onlyIf:{etagDoesNotMatch:'*'}});
   if(!used)return out(403);
   const session=await sign({...grant,kind:'session',exp:now()+600},env.PA_SIGN_KEY);
   return out(303,null,{location:'/nasdara.html','set-cookie':sessionCookie+'='+session+'; Path=/; Max-Age=600; HttpOnly; Secure; SameSite=Strict'});
  }
  if(req.method!=='GET'&&req.method!=='HEAD')return out(405);
  const name=path==='/'?'nasdara.html':path.slice(1);
  if(!files.has(name))return out(404);
  const csrf=req.headers.get('Sec-Fetch-Site');
  if(csrf==='cross-site')return out(403);
  const cookie=(req.headers.get('cookie')??'').split(';').map(x=>x.trim()).find(x=>x.startsWith(sessionCookie+'='));
  const session=await verify(cookie?.slice(sessionCookie.length+1),env.PA_SIGN_KEY,'session');
  if(!session)return name==='nasdara.html'?toPA():out(401);
  {const p=await getPolicy(env);if(!sessionLive(p,session))return name==='nasdara.html'?toPA():denied(401);if(!datasetOn(p,'nasdara.imagery.2d'))return name==='nasdara.html'?toPA():denied();}
  const meta=await env.MAP.head(name);if(!meta)return out(404);
  const range=parseRange(req.headers.get('Range'),meta.size);
  if(range===false||(!range&&name.endsWith('.bin')))return out(416,null,{'content-range':'bytes */'+meta.size});
  const type=name.endsWith('.html')?'text/html; charset=utf-8':name.endsWith('.json')?'application/json':'application/octet-stream';
  const headers={'content-type':type,'content-length':String(range?.length??meta.size),'accept-ranges':'bytes'};
  if(range)headers['content-range']='bytes '+range.offset+'-'+(range.offset+range.length-1)+'/'+meta.size;
  if(req.method==='HEAD')return out(range?206:200,null,headers);
  const obj=await env.MAP.get(name,range?{range}:undefined);if(!obj)return out(404);
  return out(range?206:200,obj.body,headers);
 }catch(e){
  let where='request',team=false;try{const p=new URL(req.url).pathname;where=req.method+' '+p;team=p.startsWith('/_team/');}catch{}
  logError(where,e);
  // team requests get the CORS headers too, so the browser reports the 503 instead of a CORS error
  return team?teamOut(503,null,{'retry-after':'10'}):out(503,null,{'retry-after':'10'});
 }
}};

const teamCors={'access-control-allow-origin':origin,'access-control-allow-credentials':'true','cross-origin-resource-policy':'same-site','vary':'Origin'};
const teamRange={'access-control-expose-headers':'Content-Length, Content-Type'};
const teamMeta={
 'data/roads/nasdara_smooth.json':'nasdara_smooth.json',
 'data/roads/nasdara_footpaths_smooth.json':'nasdara_footpaths_smooth.json',
 'data/buildings/nasdara_buildings.json':'nasdara-team-buildings.json'
};
const manifest={maps:{nasdara:{layers:{
 sat:{tileTemplate:'tiles/nasdara/sat/{z}/{x}/{y}.jpg',maxZoom:6,tileSize:256},
 topo:{tileTemplate:'tiles/nasdara/topo/{z}/{x}/{y}.jpg',maxZoom:5,tileSize:256},
 paper:{tileTemplate:'tiles/nasdara/topo/{z}/{x}/{y}.jpg',maxZoom:5,tileSize:256},
 hillshade:{tileTemplate:'../nasdara/elevation/hillshade/{z}/{x}/{y}.png',maxZoom:4,tileSize:256}
}}}};
const teamOut=(status,body=null,extra={})=>out(status,body,{...teamCors,...teamRange,...extra});
const teamJson={'content-type':'application/json'};
let teamIndexTask=null, photoIndexTask=null; let photoIndexUntil=0;
function getTeamIndex(env,photo=false){
 const old=photo?(Date.now()<photoIndexUntil?photoIndexTask:null):teamIndexTask;if(old)return old;
 const promise=env.MAP.get(photo?'team-photo-index.json':'nasdara-v1-index.json').then(x=>{if(!x)throw Error('Map index missing');return x.json();});
 if(photo){photoIndexTask=promise;photoIndexUntil=Date.now()+30_000;}else teamIndexTask=promise;
 promise.catch(()=>{if(photo){if(photoIndexTask===promise)photoIndexTask=null;}else teamIndexTask=null;});
 return promise;
}

let detailIndexTask;
async function detailTile(env,method,id){
 if(!detailIndexTask){
  detailIndexTask=env.MAP.get('nasdara-detail-v1-index.json').then(o=>o?o.json():null);
  detailIndexTask.then(x=>{if(!x)detailIndexTask=null},()=>{detailIndexTask=null});
 }
 const idx=await detailIndexTask;
 if(!idx||!Object.hasOwn(idx,id))return null;
 const [sh,offset,length]=idx[id];
 if(!Number.isSafeInteger(sh)||sh<0||sh>7||!Number.isSafeInteger(offset)||offset<0||!Number.isSafeInteger(length)||length<500||length>300000)return null;
 const key='nasdara-detail-v1-'+sh+'.bin', head=method==='HEAD';
 const o=head?await env.MAP.head(key):await env.MAP.get(key,{range:{offset,length}});
 if(!o||offset+length>o.size)return null;
 return teamOut(200,head?null:o.body,{'content-type':'image/jpeg','content-length':String(length),'x-pa-imagery':'close-zoom-v1'});
}
async function teamRoute(req,env,url){
 const reqOrigin=req.headers.get('Origin'),site=req.headers.get('Sec-Fetch-Site');
 if((reqOrigin&&reqOrigin!==origin&&reqOrigin!==url.origin)||site==='cross-site')return out(403);
 const hasOrigin=reqOrigin===origin;
 if(req.method==='OPTIONS')return hasOrigin?teamOut(204,null,{'access-control-allow-methods':'GET, HEAD, POST','access-control-allow-headers':'content-type'}):out(403);
 if(url.pathname==='/_team/session'&&req.method==='POST'){
  if(!hasOrigin||!(req.headers.get('content-type')??'').startsWith('application/x-www-form-urlencoded'))return out(403);
  const grant=await verify(new URLSearchParams(await boundedText(req,1000)).get('grant'),env.PA_SIGN_KEY,'grant');
  if(!grant)return teamOut(403);
  if(!anyImageryOn(await getPolicy(env),await getRegistry(env)))return teamOut(403,null,{'x-pa-denied':'policy'});
  const used=await env.GRANTS.put('redeemed/'+grant.nonce,'1',{onlyIf:{etagDoesNotMatch:'*'}});
  if(!used)return teamOut(403);
  const session=await sign({...grant,kind:'session',exp:now()+600},env.PA_SIGN_KEY);
  return teamOut(204,null,{'set-cookie':sessionCookie+'='+session+'; Path=/; Max-Age=600; HttpOnly; Secure; SameSite=Strict'});
 }
 if(req.method!=='GET'&&req.method!=='HEAD')return teamOut(405);
 const cookie=(req.headers.get('cookie')??'').split(';').map(x=>x.trim()).find(x=>x.startsWith(sessionCookie+'='));
 const session=await verify(cookie?.slice(sessionCookie.length+1),env.PA_SIGN_KEY,'session');
 if(!session)return teamOut(401);
 const policy=await getPolicy(env);
 if(!sessionLive(policy,session))return teamOut(401,null,{'x-pa-denied':'policy'});
 if(url.pathname==='/_team/session')return teamOut(204);
 const logical=url.pathname.slice('/_team/assets/'.length);let l=logical,key=null,range,type;
 {const ds=datasetFor(l);if(ds&&!ds.every(k=>datasetOn(policy,k)))return teamOut(403,null,{'x-pa-denied':'policy'});}
 if(url.searchParams.get('pa-detail')==='v1'){
  const m=/^maps\/atlas\/tiles\/nasdara\/sat\/6\/(0|[1-9]\d?)\/(0|[1-9]\d?)\.jpg$/.exec(l);
  if(m&&+m[1]<64&&+m[2]<64){
   const sharp=await detailTile(env,req.method,m[1]+'/'+m[2]).catch(()=>null);
   if(sharp)return sharp;
  }
 }

 if(l==='maps/atlas/tile-manifest.json'){
  const reg=await getRegistry(env),m={maps:{...manifest.maps}};
  for(const [k,e] of Object.entries(reg.maps))if(datasetOn(policy,e.dataset))m.maps[k]={layers:{...e.layers,sat:{tileTemplate:'tiles/'+k+'/sat/{z}/{x}/{y}.jpg',maxZoom:e.maxZoom,tileSize:256}}};
  return teamOut(200,req.method==='HEAD'?null:JSON.stringify(m),teamJson);
 }
 const other=/^maps\/atlas\/tiles\/([a-z0-9][a-z0-9_-]{0,63})\/sat\/(\d)\/(\d{1,3})\/(\d{1,3})\.jpg$/.exec(l);
 const pub=/^maps\/atlas\/(tiles\/([a-z0-9][a-z0-9_-]{0,63})\/(?!sat\/)[a-z0-9_-]{1,24}\/\d{1,2}\/\d{1,4}\/\d{1,4}\.(?:jpg|png|webp))$/.exec(l);
 if(pub&&pub[2]!=='nasdara'){
  const reg=await getRegistry(env),e=Object.hasOwn(reg.maps,pub[2])?reg.maps[pub[2]]:null;
  if(!e||!e.publicBase)return teamOut(404);
  return teamOut(302,null,{location:e.publicBase+pub[1]});
 }
 if(other&&other[1]!=='nasdara'){
  const reg=await getRegistry(env),e=Object.hasOwn(reg.maps,other[1])?reg.maps[other[1]]:null;
  if(!e)return teamOut(404);
  if(!datasetOn(policy,e.dataset))return teamOut(403,null,{'x-pa-denied':'policy'});
  const z=+other[2],x=+other[3],y=+other[4];
  if(z>e.maxZoom||x>=(1<<z)||y>=(1<<z))return teamOut(404);
  const j=await getImageryIndex(env,other[1],e.version),id=z+'/'+x+'/'+y,v=Object.hasOwn(j,id)?j[id]:null;
  if(!Array.isArray(v)||!Number.isSafeInteger(v[0])||v[0]<0||v[0]>=e.bins)return teamOut(404);
  key='imagery/'+other[1]+'/sat-v'+e.version+'-'+v[0]+'.bin';range={offset:v[1],length:v[2]};type='image/jpeg';
 }
 else if(Object.hasOwn(teamMeta,l)){key=teamMeta[l];type='application/json';}
 else if(/^photos\/[a-f0-9]{24}\.webp$/.test(l)){
  const j=await getTeamIndex(env,true),id=l.slice(7,-5),v=Object.hasOwn(j,id)?j[id]:null;
  if(!v)return teamOut(404);key='nasdara-photos-v1.bin';range={offset:v[0],length:v[1]};type='image/webp';
 }else{
  if(!/^(?:maps\/atlas\/tiles\/nasdara\/(?:sat|topo)\/[0-6]\/\d{1,2}\/\d{1,2}\.jpg|maps\/nasdara\/elevation\/(?:hillshade|terrain)\/[0-4]\/\d{1,2}\/\d{1,2}\.png|maps\/nasdara\/elevation\/tile-settings\.json|maps\/nasdara\/elevation\/nasdara_height16\.png|maps\/nasdara\/imagery\/Nasdara_Screenshot_Fine_(?:2048|8064)\.jpg|data\/roads\/nasdara_bridges\.json)$/.test(l))return teamOut(404);
  const j=await getTeamIndex(env),v=Object.hasOwn(j,l)?j[l]:null;
  if(!v||![0,1,2].includes(v[0]))return teamOut(404);
  key='nasdara-v1-'+v[0]+'.bin';range={offset:v[1],length:v[2]};
  type=l.endsWith('.json')?'application/json':l.endsWith('.jpg')?'image/jpeg':'image/png';
 }
 if(range&&(!Number.isSafeInteger(range.offset)||!Number.isSafeInteger(range.length)||range.offset<0||range.length<1||range.length>20_000_000))return teamOut(404);
 if(req.method==='HEAD'){
  const o=await env.MAP.head(key);if(!o)return teamOut(404);
  return teamOut(200,null,{'content-type':type,'content-length':String(range?.length??o.size)});
 }
 const o=await env.MAP.get(key,range?{range}:undefined);if(!o){logError('missing '+key,'R2 returned nothing');return teamOut(404);}
 return teamOut(200,o.body,{'content-type':type,'content-length':String(range?.length??o.size)});
}
