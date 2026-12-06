(function(){
"use strict";
const root=document.getElementById("portfolio"), status=document.getElementById("status");
const api=window.NovaraApi, auth=window.NovaraAuth;
let generation=0;
function node(tag,text,parent){const el=document.createElement(tag);el.textContent=text;if(parent)parent.appendChild(el);return el}
function temperature(v){return typeof v==="number"&&Number.isFinite(v)?v.toFixed(1)+" °F":"Unavailable"}
async function load(){
 const run=++generation;root.replaceChildren();status.textContent="Verifying access…";
 try{
  if(!auth.getToken())throw Error("Sign in required.");
  await api.getSession();
  const [sites,systems]=await Promise.all([api.getSites(),api.getSystems()]);
  if(run!==generation)return;
  const groups=new Map((sites.sites||[]).map(s=>[s.siteId,{site:s,systems:[]}]));
  for(const s of systems.systems||[]){if(groups.has(s.siteId)&&/domestic hot water|^dhw$/i.test(s.systemType||""))groups.get(s.siteId).systems.push(s)}
  let count=0;const jobs=[];
  for(const {site,systems:rows} of groups.values()){
   if(!rows.length)continue;
   const section=node("section","",root);node("h2",site.name||site.siteId,section);
   for(const s of rows){
    count++;const row=node("article","",section),left=node("div","",row),right=node("div","",row);
    const link=node("a",s.systemName||s.systemId,left);
    link.href="system-detail.html?"+new URLSearchParams({siteId:s.siteId,systemId:s.systemId});
    const reported=/offline/i.test(s.status||"");
    node("small",reported?"Offline — recorded status; equipment operation unverified":"Equipment operation unverified",left);
    const detail=node("span","Loading historical readings…",right);
    jobs.push(async()=>{try{
     const data=await api.getReadings(s.siteId,3,s.systemId);
     if(run!==generation)return;
     const points=data.points||[], last=points[points.length-1];
     detail.textContent=last?"Supply "+temperature(last.t1)+" | Return "+temperature(last.t2):"No recent readings available";
     const stamp=Date.parse(data.lastUpdate||"");
     node("small",Number.isFinite(stamp)?"Last stored reading: "+new Date(stamp).toLocaleString()+" — historical, not live":"Data timestamp unavailable",right);
    }catch(e){if(run===generation)detail.textContent="Readings unavailable"}});
   }
  }
  status.textContent=count+" assigned DHW systems. Stored readings only; live connection not verified.";
  for(let i=0;i<jobs.length;i+=3)await Promise.all(jobs.slice(i,i+3).map(f=>f()));
 }catch(e){if(run===generation){root.replaceChildren();status.textContent="Unable to verify access or load assigned systems. Sign in again or contact support.";const a=node("a","Sign in",root);a.href="login.html"}}
}
document.getElementById("refresh").addEventListener("click",load);
document.getElementById("logout").addEventListener("click",()=>auth.logout("login.html"));
load();
})();