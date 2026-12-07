(function(){
"use strict";
const el=id=>document.getElementById(id),api=window.NovaraApi,auth=window.NovaraAuth;
let lang="en",assigned=new Set();
const tr=(a,b)=>lang==="es"?b:a;
async function init(){
 try{
  if(!auth||!auth.getToken())throw Error("auth");
  const session=await api.getSession();lang=session.user&&session.user.language==="es"?"es":"en";
  document.documentElement.lang=lang;
  document.querySelectorAll("[data-es]").forEach(n=>{if(lang==="es")n.textContent=n.dataset.es});
  const [sites,systems]=await Promise.all([api.getSites(),api.getSystems()]);
  const names=new Map((sites.sites||[]).map(s=>[s.siteId,s.siteName||s.name||s.siteId]));
  for(const s of systems.systems||[]){
   if(!names.has(s.siteId)||!/^dhw$|domestic hot water/i.test(s.systemType||""))continue;
   const option=document.createElement("option");option.value=s.systemId;option.textContent=names.get(s.siteId)+" — "+(s.systemName||s.systemId);el("system").appendChild(option);assigned.add(s.systemId);
  }
  el("fields").disabled=!assigned.size;
  el("status").textContent=assigned.size?tr("Assigned systems verified.","Sistemas asignados verificados."):tr("No assigned systems.","No hay sistemas asignados.");
 }catch(e){el("status").textContent=tr("Unable to verify access.","No se pudo verificar el acceso.");}
}
el("alarm").addEventListener("submit",e=>{
 e.preventDefault();
 const low=el("low").valueAsNumber,high=el("high").valueAsNumber,delay=el("delay").valueAsNumber;
 const ok=assigned.has(el("system").value)&&Number.isFinite(low)&&Number.isFinite(high)&&low<high&&Number.isInteger(delay)&&delay>=0&&(el("email").checked||el("sms").checked);
 el("result").textContent=ok?tr("Draft format accepted. Safety limits and recipients remain unverified; nothing saved.","Formato del borrador válido. Límites y destinatarios sin verificar; no se guardó nada."):tr("Invalid draft: check system, temperatures, delay and notification method.","Borrador no válido: revise sistema, temperaturas, retardo y método de notificación.");
});
el("system").addEventListener("change",()=>{for(const id of ["low","high","delay"])el(id).value="";el("email").checked=false;el("sms").checked=false;el("result").textContent="";});
init();
})();