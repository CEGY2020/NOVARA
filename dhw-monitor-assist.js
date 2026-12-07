(function(){"use strict";
const el=id=>document.getElementById(id),api=window.NovaraApi,auth=window.NovaraAuth;
let lang="en",authorized=false;
const tr=(a,b)=>lang==="es"?b:a;
el("guide").disabled=true;
async function init(){try{
 if(!auth||!auth.getToken())throw Error("auth");
 const session=await api.getSession();lang=session.user&&session.user.language==="es"?"es":"en";
 document.documentElement.lang=lang;document.querySelectorAll("[data-es]").forEach(n=>{if(lang==="es")n.textContent=n.dataset.es});
 const [sites,systems]=await Promise.all([api.getSites(),api.getSystems()]);
 const names=new Map((sites.sites||[]).map(s=>[s.siteId,s.siteName||s.name||s.siteId]));
 for(const s of systems.systems||[])if(names.has(s.siteId)&&/^(dhw|domestic hot water)$/i.test(s.systemType||""))el("system").add(new Option(names.get(s.siteId)+" — "+(s.systemName||s.systemId),s.systemId));
 authorized=el("system").options.length>0;el("fields").disabled=!authorized;el("guide").disabled=!authorized;el("access").textContent=authorized?tr("Assigned systems verified.","Sistemas asignados verificados."):tr("No assigned systems.","Sin sistemas asignados.");
}catch(e){el("access").textContent=tr("Unable to verify access.","No se pudo verificar el acceso.");}}
el("monitor").addEventListener("submit",async e=>{e.preventDefault();if(!authorized)return;el("fields").disabled=true;try{
 const data=await api.sendJson("/api/dhw/draft","POST",{action:"monitoring",systems:[el("system").value],duration:el("duration").valueAsNumber,warning:el("warning").valueAsNumber});
 const p=data.preview;el("result").textContent=tr("Desired interval: 1 minute. Device interval unconfirmed. Warning: ","Intervalo deseado: 1 minuto. Intervalo del dispositivo sin confirmar. Aviso: ")+new Date(p.warningAt).toLocaleString(lang)+" | "+tr("Expiry: ","Vencimiento: ")+new Date(p.expiresAt).toLocaleString(lang)+" | "+tr("No command sent.","No se envió ningún comando.");
}catch(e){el("result").textContent=tr("Request could not be validated.","No se pudo validar la solicitud.");}finally{el("fields").disabled=!authorized;}});
const guides={offline:[["Check the timestamp of the last reading; do not assume equipment has stopped.","Revise la fecha de la última lectura; no suponga que el equipo se detuvo."],["Visually check accessible communication indicators without opening equipment.","Revise visualmente los indicadores accesibles sin abrir el equipo."],["Report the system ID, last timestamp and observations to AEM support.","Informe a soporte de AEM el ID, la última fecha y sus observaciones."]],cold:[["Record the time, location and displayed temperature.","Registre hora, ubicación y temperatura indicada."],["Check whether multiple locations are affected; do not change setpoints.","Verifique si hay varias áreas afectadas; no cambie ajustes."],["Contact authorized service personnel for assessment.","Contacte al personal de servicio autorizado."]],fault:[["Record the exact displayed fault code and system ID.","Registre el código exacto y el ID del sistema."],["Photograph the accessible display if safe.","Fotografíe la pantalla accesible si es seguro."],["Contact authorized technical support; do not repeatedly reset the equipment.","Contacte soporte técnico autorizado; no reinicie el equipo repetidamente."]]};
el("guide").onclick=()=>{if(!authorized)return;el("steps").replaceChildren();for(const pair of guides[el("issue").value]){const li=document.createElement("li");li.textContent=tr(...pair);el("steps").appendChild(li)}};
init();})();