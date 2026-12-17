// The user activates this extension on a single tab. No page content is polled.
let epoch=0;
function badge(text){
  chrome.action.setBadgeBackgroundColor({color:'#5041c9'});
  chrome.action.setBadgeText({text});
}
async function request(link,op,body={}){
  const [port]=link.code.split("-");
  const res=await fetch("http://127.0.0.1:"+Number(port)+"/"+op,{
    method:"POST",cache:"no-store",redirect:"error",credentials:"omit",
    headers:{"Content-Type":"application/json",Authorization:"Bearer "+link.code},
    body:JSON.stringify(body),signal:AbortSignal.timeout(15000)});
  if(!res.ok)throw Error('Pair again in Tara.');
  return await res.json();
}
async function run(link,job){
  const tab=await chrome.tabs.get(link.tab);
  if(!tab.active || !tab.url?.startsWith("https://mail.google.com/mail/") || !job)throw Error("Select the connected Gmail tab.");
  const target={tabId:link.tab,frameIds:[0]};
  await chrome.scripting.executeScript({target,files:["gmail.js"],world:"ISOLATED"});
  const [record]=await chrome.scripting.executeScript({target,world:"ISOLATED",
    func:async(op)=>globalThis.taraMail(op),args:[job]});
  return record.result || {ok:false,message:"Gmail did not verify this action."};
}
async function waitForCommands(link,n){
  try{
    while(epoch===n){
      const msg=await request(link,"poll");
      if(n!==epoch)break;
      if(msg.id){
        let result;
        try { result=await run(link,msg.task); }
        catch { result={ok:false,message:"Select the linked Gmail tab. Check the draft before retrying."}; }
        await request(link,"result",{id:msg.id,result});
      }
    }
  }catch{
    if(n===epoch){++epoch;badge("");await chrome.storage.session.remove("link");}
  }
}
chrome.runtime.onMessage.addListener((m,sender,respond)=>{
  if(sender.id!==chrome.runtime.id || sender.url!==chrome.runtime.getURL("popup.html"))return;
  (async()=>{
    ++epoch;badge("");
    await chrome.storage.session.remove("link");
    if(m.action==="end"){respond({message:"Disconnected."});return;}
    if(m.action!=="pair" || !/^\d{4,5}-[\w-]{22}$/.test(m.code))throw Error();
    const link={code:m.code,tab:m.tab};
    await request(link,"pair");
    await chrome.storage.session.set({link});
    badge("On");
    respond({message:"Connected. Close this popup and keep this Gmail tab active."});
    waitForCommands(link,epoch);
  })().catch(()=>respond({message:"Connection failed. Obtain a fresh code in Tara."}));
  return true;
});
chrome.tabs.onRemoved.addListener(async(id)=>{
  const {link}=await chrome.storage.session.get("link");
  if(link && id===link.tab){++epoch;badge("");await chrome.storage.session.remove("link");}
});
