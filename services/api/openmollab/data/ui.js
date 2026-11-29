"use strict";
const $ = id => document.getElementById(id);
const text = (id,value) => { $(id).textContent = value; };
const api = "/api/v1";
const state = { project:null, record:null, run:null, candidate:null, release:null, report:null, review:{}, statusCustom:false };
const I18N = {
  zh: {
    subtitle:"离线实验记录与引物分析", tokenLabel:"会话令牌", connect:"连接本机",
    projects:"项目", projectName:"项目名", create:"新建", sequences:"序列",
    importDemo:"导入 ACTB 演示序列", format:"格式", fmtRaw:"DNA 文本", openFile:"打开文件",
    orPaste:"或粘贴", importIntoProject:"导入当前项目", openSequence:"打开一个序列",
    start:"起点", end:"终点", strand:"方向", strandFwd:"正链", strandRev:"反链",
    translate:"翻译", inspectRange:"查看区段", revisionsSummary:"修订历史与编辑",
    viewRevision:"查看修订", restoreRevision:"把所选旧版恢复为新修订", name:"名称",
    saveRevision:"保存为新修订", features:"注释", original:"原件", candidates:"候选引物",
    profile:"预设", profStd:"常规 PCR", profQpcr:"短扩增子", polymerase:"聚合酶", polyStd:"标准盐校正", limit:"上限",
    useTarget:"使用上方正链区段作目标", avoidHairpins:"避让模板发夹", runPrimer3:"运行 Primer3",
    primerNote:"支持任意线性/环状 DNA 与 cDNA 序列的本地 Primer3 引物设计、热力学、PCR 模拟与自定义 BLAST 面板匹配。",
    reviewTitle:"复核与报告", noCandidate:"还未选择候选", thermo:"热力学", pcr:"模板模拟",
    reference:"建立/载入内置面板", specificity:"面板匹配", validationSummary:"记录实验复核",
    batch:"批次", method:"方法", date:"实验日期", conclusion:"人工结论",
    stUntested:"未验证", stPassed:"通过", stFailed:"未通过", stReview:"待复核",
    notes:"备注", saveBatch:"保存批次记录", generateReport:"保存候选并生成报告",
    reportHistory:"项目历史报告", scopeNote:"范围：已有版本的本地小面板，非全基因组特异性或实验结论。",
    initialStatus:"请在上方填入本机数据目录里的 session-token。",
    done:"完成", open:"打开", timeout:"等待超时，可通过作业 ID 查状态：",
    projectPrefix:"项目：", revPrefix:"修订 ", needProject:"请先选择或新建项目。",
    needRecord:"请先导入并打开序列。", na:"不适用", ambig:"模糊碱基",
    translation:"翻译", candPrefix:"候选 ", needCandidate:"请先运行分析并选择一个候选。",
    candSwitched:"候选已切换，请重试。", actConnect:"读取本机项目", actNewProject:"新建项目",
    actDemo:"导入公开 ACTB 示例", actImport:"导入", actInspect:"查看区间",
    actRevision:"读取修订", actEdit:"保存新修订", editOldErr:"当前打开的是旧版，请先恢复为新修订或查看最新版本。",
    actRestore:"恢复旧版", restoreLatestErr:"请选择旧的修订。", actDesign:"引物设计",
    seqSwitched:"已切换序列，请重试。", noCandidates:"没有符合条件的候选。",
    actThermo:"热力学计算", actPcr:"模板模拟", actRef:"本地面板", refLoaded:"三条转录本 · ",
    actSpec:"面板匹配", needRef:"请先建立或载入本地面板。", actValidation:"保存实验记录",
    actReport:"生成报告", actExportSeq:"导出序列", actDownloadReport:"下载报告",
    needReport:"请先生成报告。"
  },
  en: {
    subtitle:"Offline Lab Records & Primer Analysis", tokenLabel:"Session Token", connect:"Connect",
    projects:"Projects", projectName:"Project Name", create:"Create", sequences:"Sequences",
    importDemo:"Import ACTB Demo", format:"Format", fmtRaw:"Raw DNA", openFile:"Open File",
    orPaste:"Or Paste", importIntoProject:"Import to Project", openSequence:"Open a Sequence",
    start:"Start", end:"End", strand:"Strand", strandFwd:"Forward (+)", strandRev:"Reverse (-)",
    translate:"Translate", inspectRange:"Inspect Range", revisionsSummary:"Revisions & Edit",
    viewRevision:"View Revision", restoreRevision:"Restore Selected Revision as Latest", name:"Name",
    saveRevision:"Save as New Revision", features:"Annotations", original:"Original", candidates:"Primer Candidates",
    profile:"Profile", profStd:"Standard PCR", profQpcr:"Short Amplicon (qPCR)", polymerase:"Polymerase", polyStd:"Standard Salt", limit:"Limit",
    useTarget:"Use range above as target", avoidHairpins:"Avoid Template Hairpins", runPrimer3:"Run Primer3",
    primerNote:"Local Primer3 primer design, thermodynamics, in-silico PCR, and custom BLAST panel checks for any linear or circular DNA/cDNA.",
    reviewTitle:"Review & Reports", noCandidate:"No candidate selected", thermo:"Thermodynamics", pcr:"In-silico PCR",
    reference:"Build/Load Built-in Panel", specificity:"Panel Specificity", validationSummary:"Record Lab Validation",
    batch:"Batch", method:"Method", date:"Date", conclusion:"Manual Status",
    stUntested:"Untested", stPassed:"Passed", stFailed:"Failed", stReview:"Needs Review",
    notes:"Notes", saveBatch:"Save Validation", generateReport:"Save Candidate & Generate Report",
    reportHistory:"Project Report History", scopeNote:"Scope: versioned local panel only, not whole-genome specificity or experimental proof.",
    initialStatus:"Enter the session-token from your local data directory above.",
    done:"Done", open:"Open", timeout:"Timed out; check status via job ID: ",
    projectPrefix:"Project: ", revPrefix:"Rev ", needProject:"Please select or create a project first.",
    needRecord:"Please import and open a sequence first.", na:"N/A", ambig:"Ambiguous",
    translation:"Translation", candPrefix:"Candidate ", needCandidate:"Run primer design and select a candidate first.",
    candSwitched:"Candidate changed; please retry.", actConnect:"Load projects", actNewProject:"Create project",
    actDemo:"Import ACTB demo", actImport:"Import", actInspect:"Inspect range",
    actRevision:"Load revision", actEdit:"Save revision", editOldErr:"Viewing an older revision; restore or open latest first.",
    actRestore:"Restore revision", restoreLatestErr:"Select an older revision to restore.", actDesign:"Design primers",
    seqSwitched:"Sequence changed; please retry.", noCandidates:"No matching primer candidates found.",
    actThermo:"Thermodynamics", actPcr:"In-silico PCR", actRef:"Reference panel", refLoaded:"3 transcripts · ",
    actSpec:"Panel specificity", needRef:"Build or load a local panel first.", actValidation:"Save validation",
    actReport:"Generate report", actExportSeq:"Export sequence", actDownloadReport:"Download report",
    needReport:"Generate a report first."
  }
};
let lang = (()=>{ try{ return localStorage.getItem("openmollab.lang")==="en"?"en":"zh"; }catch{ return "zh"; } })();
const t = key => (I18N[lang] && I18N[lang][key]) || I18N.zh[key] || key;
function applyLang(){
  document.documentElement.lang = lang==="en" ? "en" : "zh-CN";
  $("lang").value = lang;
  document.querySelectorAll("[data-i18n]").forEach(el => {
    const key = el.dataset.i18n;
    if(el.id==="sequence-title" && (state.record || state.project)) return;
    if(el.id==="selected" && state.candidate) return;
    if(el.id==="status" && state.statusCustom) return;
    el.textContent = t(key);
  });
  if(state.record){
    const r = state.record;
    text("sequence-meta", t("revPrefix")+r.revision+" · "+r.topology+" · "+r.length+" bp");
    Array.from($("revisions").options).forEach(o => { o.textContent = t("revPrefix")+o.value; });
  } else if(state.project){
    text("sequence-title", t("projectPrefix")+state.project.name);
  }
  if(state.candidate){
    text("selected", t("candPrefix")+state.candidate.rank+" · "+state.candidate.product_length+" bp");
  }
  if(state.release){
    text("reference-status", t("refLoaded")+state.release);
  }
}
$("lang").onchange = () => {
  lang = $("lang").value === "en" ? "en" : "zh";
  try{ localStorage.setItem("openmollab.lang", lang); }catch{}
  applyLang();
};
applyLang();

function fail(error){state.statusCustom=true; text("status",error.message);}
function task(labelKey, handler){return async event=>{
  if(event) event.preventDefault();
  const label = t(labelKey);
  const control=event?.submitter || event?.currentTarget;
  if(control instanceof HTMLButtonElement) control.disabled=true;
  state.statusCustom=true;
  text("status",label + "…");
  try{await handler(event); text("status",label + (lang==="en"?": ":"：") + t("done"));}catch(error){fail(error);}
  finally{if(control instanceof HTMLButtonElement) control.disabled=false;}
};}
async function request(path,{method="GET",body,blob=false}={}){
  const headers={Authorization:"Bearer "+$("token").value.trim()};
  if(body && !(body instanceof FormData)) {headers["Content-Type"]="application/json";body=JSON.stringify(body);}
  const response=await fetch(api+path,{method,headers,body,cache:"no-store"});
  if(!response.ok){
    let err; try{err=(await response.json()).error;}catch{}
    throw new Error(err ? err.code+(lang==="en"?": ":"：")+err.message : "HTTP "+response.status);
  }
  return blob ? response.blob() : response.json();
}
async function run(path,body){
  const queued=await request(path,{method:"POST",body});
  const expires=Date.now()+130000;
  while(Date.now()<expires){
    const item=await request("/jobs/"+queued.job_id);
    if(item.state==="succeeded") return item;
    if(["failed","interrupted","cancelled","timed_out"].includes(item.state)) throw new Error(item.error?.message || item.state);
    await new Promise(resolve=>setTimeout(resolve,300));
  }
  throw new Error(t("timeout")+queued.job_id);
}
function renderList(id,items,label,select){
  $(id).replaceChildren(...items.map(item=>{
    const li=document.createElement("li");const button=document.createElement("button");
    button.textContent=label(item);button.onclick=task("open",()=>select(item));li.append(button);return li;
  }));
}
async function refresh(){const data=await request("/projects");renderList("projects",data.items,p=>p.name,selectProject);}
function clearReview(){
  state.candidate=null;state.report=null;state.review={};
  text("selected",t("noCandidate"));text("results","");$("downloads").hidden=true;
}
async function refreshReports(id){
  const data=await request("/projects/"+id+"/reports");
  if(state.project?.id===id) renderList("reports",data.items,r=>r.created_at+" · "+r.report_id.slice(0,10),r=>{
    state.report=r.report_id;$("downloads").hidden=false;
  });
}
async function selectProject(p){
  state.project=p;state.record=null;state.run=null;clearReview(); $("candidates").replaceChildren();
  text("sequence-title",t("projectPrefix")+p.name);text("sequence-meta","");text("sequence","");text("features","");text("stats","");
  const data=await request("/projects/"+p.id+"/sequences");renderList("sequences",data.items,s=>s.name,selectSequence);
  await refreshReports(p.id);
}
async function selectSequence(s,version){
  const suffix=version ? "?revision="+encodeURIComponent(version) : "";
  state.record=await request("/sequences/"+s.id+suffix);state.run=null;clearReview();$("candidates").replaceChildren();
  const r=state.record;const f=$("inspect").elements;
  f.start.value=0;f.end.value=r.length;f.strand.value=1;
  text("sequence-title",r.name);text("sequence-meta",t("revPrefix")+r.revision+" · "+r.topology+" · "+r.length+" bp");
  text("features",JSON.stringify(r.features,null,2));
  const versions=(await request("/sequences/"+r.id+"/revisions")).items;
  $("revisions").replaceChildren(...versions.map(item=>{
    const option=document.createElement("option");option.value=item.revision;option.textContent=t("revPrefix")+item.revision;
    option.selected=item.revision===r.revision;return option;
  }));
  $("edit-sequence").elements.name.value=r.name;
  $("edit-sequence").elements.text.value=r.sequence;
  await inspect();
}
function projectId(){if(!state.project) throw new Error(t("needProject"));return state.project.id;}
function record(){if(!state.record) throw new Error(t("needRecord"));return state.record;}
async function inspect(){
  const r=record(), f=$("inspect").elements;
  const result=await request("/sequences/"+r.id+"/inspect",{method:"POST",body:{revision:r.revision,
     start:Number(f.start.value),end:Number(f.end.value),strand:Number(f.strand.value),translate:f.translate.checked}});
  const gc=result.gc_percent_known_acgt;
  text("stats",result.length+" bp · GC "+(gc===null?t("na"):gc.toFixed(2)+"%")+" · "+t("ambig")+" "+result.ambiguous_bases+
     (result.translation?" · "+t("translation")+" "+result.translation.amino_acids:""));
  text("sequence",result.sequence.match(/.{1,70}/g)?.join("\n") || "");
}
function choose(pair){
  clearReview();state.candidate=pair;text("selected",t("candPrefix")+pair.rank+" · "+pair.product_length+" bp");
}
function reviewInput(){
  if(!state.candidate || !state.run) throw new Error(t("needCandidate"));
  return {project_id:projectId(),design_run_id:state.run,candidate_id:state.candidate.id};
}
async function review(kind,path,extra={}){
  const key=reviewInput();const result=await run(path,{...key,...extra});
  if(state.candidate?.id!==key.candidate_id) throw new Error(t("candSwitched"));
  const item=await request("/runs/"+result.run_id);
  if(kind!=="thermo"){
    item.result.products=(await request("/runs/"+result.run_id+"/products")).items;
  }
  state.review[kind]=result.run_id;
  text("results",JSON.stringify(item.result,null,2));
}
async function download(path,name){
  const link=document.createElement("a");link.href=URL.createObjectURL(await request(path,{blob:true}));link.download=name;link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),1000);
}
$("connect").onclick=task("actConnect",refresh);
$("new-project").onsubmit=task("actNewProject",async event=>{
  const p=await request("/projects",{method:"POST",body:{name:event.target.elements.name.value}});
  event.target.reset();await refresh();await selectProject(p);
});
$("demo").onclick=task("actDemo",async()=>{
  const id=projectId();
  const result=await request("/projects/"+id+"/sequences/import-reviewed",{method:"POST",body:{accession:"NM_001101.5"}});
  if(state.project?.id===id){await selectProject(state.project);await selectSequence(result.records[0]);}
});
$("import").onsubmit=task("actImport",async event=>{
  const id=projectId(), f=event.target.elements;
  let body={format:f.format.value,text:f.text.value};
  if(f.file.files.length){body=new FormData();body.set("format",f.format.value);body.set("file",f.file.files[0]);}
  const result=await request("/projects/"+id+"/sequences/import",{method:"POST",body});
  await selectProject(state.project);if(result.records.length) await selectSequence(result.records[0]);event.target.reset();
});
$("inspect").onsubmit=task("actInspect",inspect);
$("revisions").onchange=task("actRevision",()=>selectSequence(record(),Number($("revisions").value)));
$("edit-sequence").onsubmit=task("actEdit",async event=>{
  const r=record(), f=event.target.elements;
  const latest=await request("/sequences/"+r.id);
  if(latest.revision!==r.revision) throw new Error(t("editOldErr"));
  const patch={expected_revision:r.revision,name:f.name.value};
  if(f.text.value!==r.sequence) patch.sequence=f.text.value;
  await request("/sequences/"+r.id,{method:"PATCH",body:patch});
  await selectSequence(r);
});
$("restore").onclick=task("actRestore",async()=>{
  const r=record(), latest=await request("/sequences/"+r.id);
  if(latest.revision===r.revision) throw new Error(t("restoreLatestErr"));
  await request("/sequences/"+r.id+"/restore",{method:"POST",body:{expected_revision:latest.revision,revision:r.revision}});
  await selectSequence(r);
});
$("design").onsubmit=task("actDesign",async event=>{
  const r=record(), f=event.target.elements;
  const input={project_id:projectId(),template:{sequence_id:r.id,revision:r.revision},
      parameters:{profile:f.profile.value,candidate_count:Number(f.count.value),
      avoid_template_hairpins:Boolean(f.avoidHairpins?.checked),
      conditions:{polymerase:f.polymerase?.value || "standard"}}};
  if(f.target.checked){
    const coords=$("inspect").elements;
    input.target={strand:Number(coords.strand.value),segments:[{start:Number(coords.start.value),end:Number(coords.end.value)}]};
  }
  const job=await run("/primers/design",input);
  if(state.record?.id!==r.id) throw new Error(t("seqSwitched"));
  state.run=job.run_id;clearReview();
  const candidates=await request("/runs/"+state.run+"/candidates");
  renderList("candidates",candidates.items,p=>"#"+p.rank+" · "+p.product_length+" bp · "+p.forward.sequence+" / "+p.reverse.sequence,choose);
  if(!candidates.total){const item=document.createElement("li");item.textContent=t("noCandidates");$("candidates").append(item);}
});
$("thermo").onclick=task("actThermo",()=>review("thermo","/primers/analyze"));
$("pcr").onclick=task("actPcr",()=>review("pcr","/pcr/simulate"));
$("reference").onclick=task("actRef",async()=>{
  const list=await request("/references");const prior=list.items.find(x=>x.id==="reviewed-transcripts-v1");
  state.release=prior?.active_release_id || (await run("/references/import",{})).reference_release_id;
  text("reference-status",t("refLoaded")+state.release);
});
$("specificity").onclick=task("actSpec",()=>{
  if(!state.release) throw new Error(t("needRef"));
  return review("specificity","/primers/specificity",{reference_release_id:state.release});
});
async function saveSelected(used){
  const key={design_run_id:used.design_run_id,candidate_id:used.candidate_id};
  return request("/projects/"+used.project_id+"/primer-pairs",{method:"POST",body:key});
}
$("validation").onsubmit=task("actValidation",async event=>{
  const used=reviewInput(), f=event.target.elements, pair=await saveSelected(used);
  await request("/projects/"+used.project_id+"/validations",{method:"POST",body:{
    saved_pair_id:pair.saved_pair_id,batch:f.batch.value,method:f.method.value,date:f.date.value,
    status:f.status.value,notes:f.notes.value}});
  event.target.reset();
});
$("report").onclick=task("actReport",async()=>{
  const used=reviewInput(), id=used.project_id, review={...state.review};
  const p=await saveSelected(used);
  const job=await run("/projects/"+id+"/reports",{saved_pair_id:p.saved_pair_id,
     thermo_run_id:review.thermo,simulation_run_id:review.pcr,specificity_run_id:review.specificity});
  if(state.candidate?.id===used.candidate_id){state.report=job.report_id;$("downloads").hidden=false;}
  await refreshReports(id);
});
document.querySelectorAll("[data-seq-format]").forEach(b=>b.onclick=task("actExportSeq",async()=>{
  const r=record(), f=b.dataset.seqFormat; await download("/sequences/"+r.id+"/export?format="+f,"sequence."+f);
}));
document.querySelectorAll("[data-report-format]").forEach(b=>b.onclick=task("actDownloadReport",async()=>{
  const f=b.dataset.reportFormat; if(!state.report) throw new Error(t("needReport"));
  await download("/reports/"+state.report+"?format="+f,"openmollab-report."+f);
}));
