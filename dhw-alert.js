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
function addRecipient(){
 if(el("recipients").children.length>=20)return;
 const row=document.createElement("div");
 const channel=document.createElement("select"),address=document.createElement("input"),language=document.createElement("select"),remove=document.createElement("button");
 channel.className="channel";address.className="address";language.className="language";
 for(const [v,label] of [["email",tr("Email","Correo electrónico")],["sms","SMS"]])channel.add(new Option(label,v));
 for(const [v,label] of [["en","English"],["es","Español"]])language.add(new Option(label,v));
 channel.setAttribute("aria-label",tr("Channel","Canal"));address.setAttribute("aria-label",tr("Recipient address or phone","Correo o teléfono"));language.setAttribute("aria-label",tr("Recipient language","Idioma del destinatario"));
 address.required=true;address.placeholder=tr("Email or +country code number","Correo o número con +código de país");address.maxLength=254;
 remove.type="button";remove.textContent=tr("Remove","Eliminar");remove.onclick=()=>row.remove();
 row.append(channel,address,language,remove);el("recipients").appendChild(row);
}
el("add-recipient").addEventListener("click",addRecipient);
el("alarm").addEventListener("submit",async e=>{
 e.preventDefault();
 const systems=Array.from(el("system").selectedOptions,o=>o.value);
 const low=el("low").valueAsNumber,high=el("high").valueAsNumber,delay=el("delay").valueAsNumber;
 const recipients=Array.from(el("recipients").children,r=>({channel:r.querySelector(".channel").value,address:r.querySelector(".address").value.trim(),language:r.querySelector(".language").value}));
 if(!systems.length||!systems.every(s=>assigned.has(s))||!Number.isFinite(low)||!Number.isFinite(high)||low>=high||!Number.isInteger(delay)||delay<0||!recipients.length){el("result").textContent=tr("Check draft inputs.","Revise los datos.");return}
 el("fields").disabled=true;
 try{
 const data=await api.sendJson("/api/dhw/draft","POST",{action:"alarm",systems,low,high,delay,recipients});
 el("result").textContent=data.valid?tr("Server validation passed. Recipient ownership unverified. Nothing saved or activated.","Validación del servidor correcta. Titularidad de destinatarios sin verificar. Nada guardado ni activado."):tr("Server rejected draft: approved limits or recipient format require review.","El servidor rechazó el borrador: revise los límites aprobados o el formato de destinatarios.");
 }catch(e){el("result").textContent=tr("Server validation unavailable. Nothing saved.","Validación del servidor no disponible. Nada guardado.")}
 finally{el("fields").disabled=false}
});
el("system").addEventListener("change",()=>{el("result").textContent=""});
init().then(addRecipient);
})();