const show = text => document.getElementById("result").textContent=text;
document.getElementById('pair').onclick=async()=>{
  const [tab]=await chrome.tabs.query({active:true,currentWindow:true});
  if(!tab?.url?.startsWith("https://mail.google.com/mail/"))return show("Select a Gmail tab first.");
  const input=document.getElementById('code'), code=input.value.trim();
  input.value="";
  if(!/^\d{4,5}-[\w-]{22}$/.test(code))return show("Copy a fresh code from Tara.");
  const result=await chrome.runtime.sendMessage({action:'pair',code,tab:tab.id});
  show(result.message);
};
document.getElementById('end').onclick=async()=>show((await chrome.runtime.sendMessage({action:'end'})).message);
