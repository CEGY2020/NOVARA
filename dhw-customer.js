(function(){
"use strict";
const root=document.getElementById("portfolio"), status=document.getElementById("status");
const api=window.NovaraApi, auth=window.NovaraAuth;
let generation=0;
const translations = {"Unavailable":"No disponible","Verifying access…":"Verificando acceso…","Sign in required.":"Debe iniciar sesión.","Offline — recorded status; equipment operation unverified":"Fuera de línea — estado registrado; funcionamiento sin verificar","Equipment operation unverified":"Funcionamiento del equipo sin verificar","Loading historical readings…":"Cargando lecturas históricas…","Supply ":"Suministro "," | Return ":" | Retorno ","No recent readings available":"No hay lecturas recientes","Last stored reading: ":"Última lectura almacenada: "," — historical, not live":" — histórica, no en tiempo real","Data timestamp unavailable":"Fecha de lectura no disponible","Readings unavailable":"Lecturas no disponibles"," assigned DHW systems. Stored readings only; live connection not verified.":" sistemas de agua caliente asignados. Solo lecturas almacenadas; conexión en tiempo real sin verificar.","Unable to verify access or load assigned systems. Sign in again or contact support.":"No se pudo verificar el acceso o cargar los sistemas asignados. Inicie sesión de nuevo o contacte a soporte.","Sign in":"Iniciar sesión"};
const selector=document.getElementById("language");
let lang="en";

function tr(s){return lang==="es"?(translations[s]||s):s}
function labels(){
 document.documentElement.lang=lang;
 selector.value=lang;
 document.getElementById("alert-link").textContent=lang==="es"?"Alertas":"Alert";
 document.getElementById("assist-link").textContent=lang==="es"?"Monitoreo y asistencia":"Monitoring & Assist";
 document.getElementById("subtitle").textContent=lang==="es"?"Agua caliente sanitaria — panel del cliente":"Domestic hot water — customer dashboard";
 document.getElementById("refresh").textContent=lang==="es"?"Actualizar":"Refresh";
 document.getElementById("logout").textContent=lang==="es"?"Cerrar sesión":"Sign out";
}
selector.addEventListener("change",async()=>{
 const requested=selector.value==="es"?"es":"en";
 selector.disabled=true;
 try{await api.sendJson("/api/users/preferences/language","PUT",{language:requested});lang=requested;labels();await load()}
 catch(e){labels();status.textContent=lang==="es"?"No se pudo guardar el idioma.":"Unable to save language preference."}
 finally{selector.disabled=false}
});
labels();

function node(tag,text,parent){const el=document.createElement(tag);el.textContent=text;if(parent)parent.appendChild(el);return el}
function temperature(v){return typeof v==="number"&&Number.isFinite(v)?v.toFixed(1)+" °F":tr("Unavailable")}
async function load(){
 const run=++generation;root.replaceChildren();status.textContent=tr("Verifying access…");
 try{
  if(!auth.getToken())throw Error(tr("Sign in required."));
  const session=await api.getSession();
  if(run!==generation)return;
  lang=session.user&&session.user.language==="es"?"es":"en";
  labels();
  const [sites,systems]=await Promise.all([api.getSites(),api.getSystems()]);
  if(run!==generation)return;
  const groups=new Map((sites.sites||[]).map(s=>[s.siteId,{site:s,systems:[]}]));
  for(const s of systems.systems||[]){if(groups.has(s.siteId)&&/domestic hot water|^dhw$/i.test(s.systemType||""))groups.get(s.siteId).systems.push(s)}
  let count=0;const jobs=[];
  for(const {site,systems:rows} of groups.values()){
   if(!rows.length)continue;
   const section=node("section","",root);node("h2",site.siteName||site.name||site.siteId,section);
   for(const s of rows){
    count++;const row=node("article","",section),left=node("div","",row),right=node("div","",row);
    const link=node("a",s.systemName||s.systemId,left);
    link.href="system-detail.html?"+new URLSearchParams({siteId:s.siteId,systemId:s.systemId});
    node("small",(lang==="es"?"Calentadores: ":"Water heaters: ")+(Number.isInteger(s.equipmentCount)?s.equipmentCount:"—"),left);
    const reported=/offline/i.test(s.status||"");
    node("small",reported?tr("Offline — recorded status; equipment operation unverified"):tr("Equipment operation unverified"),left);
    const detail=node("span",tr("Loading historical readings…"),right);
    jobs.push(async()=>{try{
     const data=await api.getReadings(s.siteId,3,s.systemId);
     if(run!==generation)return;
     const points=Array.isArray(data.points)?data.points:[], last=points[points.length-1];
     detail.textContent=last?tr("Supply ")+temperature(last.t1)+tr(" | Return ")+temperature(last.t2):tr("No recent readings available");
     const stamp=Date.parse(data.lastUpdate||"");
     if(Number.isFinite(stamp)&&Date.now()-stamp>30*60000)node("small",lang==="es"?"Lectura antigua — comunicación no verificada":"Stale reading — communication not verified",right);
     node("small",Number.isFinite(stamp)?tr("Last stored reading: ")+new Date(stamp).toLocaleString(lang==="es"?"es-US":"en-US")+tr(" — historical, not live"):tr("Data timestamp unavailable"),right);
    }catch(e){if(run===generation)detail.textContent=tr("Readings unavailable")}});
   }
  }
  status.textContent=count+tr(" assigned DHW systems. Stored readings only; live connection not verified.");
  for(let i=0;i<jobs.length;i+=3)await Promise.all(jobs.slice(i,i+3).map(f=>f()));
 }catch(e){if(run===generation){root.replaceChildren();status.textContent=tr("Unable to verify access or load assigned systems. Sign in again or contact support.");const a=node("a",tr("Sign in"),root);a.href="login.html"}}
}
document.getElementById("refresh").addEventListener("click",load);
document.getElementById("logout").addEventListener("click",()=>auth.logout("login.html"));
load();
})();