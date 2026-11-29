/* Browser smoke test. A caller starts OpenMolLab in an empty local workspace. */
import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {mkdtemp,readFile,rm} from "node:fs/promises";
import {tmpdir} from "node:os";
import {join} from "node:path";

const base = process.argv[2] || "http://127.0.0.1:8765";
const token = (await readFile(process.argv[3], "utf8")).trim();
const chrome = process.env.OPENMOLLAB_CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(base)) throw new Error("Use a local loopback server");
const profile = await mkdtemp(join(tmpdir(), "openmollab-ui-"));
const browser = spawn(chrome, ["--headless", "--disable-background-networking", "--disable-component-update",
  "--disable-sync", "--no-proxy-server", "--no-first-run", "--no-default-browser-check",
  "--remote-debugging-port=0", "--user-data-dir="+profile, base+"/ui"],
  {stdio:"ignore"});
let socket;
try {
  let target;
  for (let i=0;i<120 && !target;i++){
    try{
      const [port] = (await readFile(join(profile,"DevToolsActivePort"),"utf8")).split("\n");
      const pages = await (await fetch("http://127.0.0.1:"+port+"/json/list")).json();
      target = pages.find(p=>p.url === base+"/ui");
    }catch{}
    if(!target) await new Promise(resolve=>setTimeout(resolve,200));
  }
  assert(target, "No isolated browser tab");
  socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve,reject)=>{socket.addEventListener("open",resolve,{once:true});socket.addEventListener("error",reject,{once:true});});
  let next=0;
  function cdp(method,params){
    const id=++next;
    return new Promise((resolve,reject)=>{
      const timer=setTimeout(()=>{socket.removeEventListener("message",handler);reject(new Error("Browser step timed out"));},140000);
      function handler(event){
        const result=JSON.parse(event.data);if(result.id!==id) return;
        clearTimeout(timer); socket.removeEventListener("message",handler);
        if(result.error || result.result.exceptionDetails) reject(new Error(JSON.stringify(result.error || result.result.exceptionDetails)));
        else resolve(result.result.result.value);
      }
      socket.addEventListener("message",handler);
      socket.send(JSON.stringify({id,method,params}));
    });
  }
  const fixtures = JSON.parse(await readFile(new URL("../openmollab/data/templates.json",import.meta.url),"utf8"));
  let uiReady = false;
  for (let i = 0; i < 120 && !uiReady; i++) {
    try {
      uiReady = Boolean(await cdp("Runtime.evaluate", {
        returnByValue: true,
        expression: 'document.readyState==="complete" && !!document.getElementById("token") && typeof document.getElementById("new-project")?.onsubmit==="function"',
      }));
    } catch {}
    if (!uiReady) await new Promise(resolve => setTimeout(resolve, 150));
  }
  assert(uiReady, "Web UI did not finish initializing");
  const data=await cdp("Runtime.evaluate",{awaitPromise:true,returnByValue:true,expression:
    "("+(async function(token,sequence){
      const element=id=>document.getElementById(id);
      async function until(check){
        for(let i=0;i<220;i++){
          const value=check();if(value) return value;
          if(/^[A-Z_]{3,}：/.test((element("status")?.textContent || document.body?.innerText?.slice(0,200) || "No document"))) throw new Error((element("status")?.textContent || document.body?.innerText?.slice(0,200) || "No document"));
          await new Promise(resolve=>setTimeout(resolve,150));
        }
        throw new Error((element("status")?.textContent || document.body?.innerText?.slice(0,200) || "No document"));
      }
      await until(()=>document.readyState==="complete" && element("token"));
      element("token").value=token;
      element("new-project").elements.name.value="Browser smoke";
      element("new-project").requestSubmit();
      await until(()=>element("sequence-title").textContent.includes("Browser smoke"));
      element("demo").click();
      await until(()=>element("sequence-meta").textContent.includes("修订 1") && element("status").textContent==="导入公开 ACTB 示例：完成");
      element("design").requestSubmit();
      (await until(()=>element("candidates").querySelector("button"))).click();
      await until(()=>element("selected").textContent.includes("候选 1"));
      element("thermo").click(); await until(()=>(element("status")?.textContent || document.body?.innerText?.slice(0,200) || "No document")==="热力学计算：完成");
      element("pcr").click(); await until(()=>(element("status")?.textContent || document.body?.innerText?.slice(0,200) || "No document")==="模板模拟：完成");
      element("reference").click(); await until(()=>(element("status")?.textContent || document.body?.innerText?.slice(0,200) || "No document")==="本地面板：完成");
      element("specificity").click(); await until(()=>(element("status")?.textContent || document.body?.innerText?.slice(0,200) || "No document")==="面板匹配：完成");
      const v=element("validation"); v.elements.batch.value="synthetic-ui-test";
      v.elements.method.value="software smoke test";
      v.elements.date.value="2026-11-26"; v.elements.status.value="untested";
      v.requestSubmit();
      await until(()=>element("status").textContent==="保存实验记录：完成");
      element("report").click();
      await until(()=>!element("downloads").hidden && element("reports").querySelector("button"));
      return {candidate:element("selected").textContent,report:element("reports").textContent};
    }).toString()+")("+JSON.stringify(token)+","+JSON.stringify(fixtures[1].sequence)+")"});
  assert(data.report && data.candidate);
  console.log(JSON.stringify({status:"ok",...data}));
} finally {
  if(socket) socket.close();
  if(browser.exitCode === null) {
    const stopped = new Promise(resolve=>browser.once("exit",resolve));
    browser.kill();
    await Promise.race([stopped,new Promise(resolve=>setTimeout(resolve,2500))]);
  }
  await rm(profile,{force:true,recursive:true,maxRetries:3});
}
