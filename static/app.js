const $ = (selector, root = document) => root.querySelector(selector);
const labels = {contradiction:"Обнаружено противоречие",no_contradiction:"Противоречий не обнаружено",insufficient_information:"Недостаточно информации"};
const pages = {chat:["Чат с LLM","Диалог с языковой моделью"],"one-shot":["One-shot","Анализ закона с валидацией ответа"],workflow:["Workflow","Первичный анализ и критическая проверка заключения"],benchmark:["Тестирование","Экспериментальное сравнение качества и затрат"],structured:["Structured Outputs","ДЗ №2: сравнение режимов и восстановление после ошибок"]};
function el(tag, value, cls) { const n=document.createElement(tag); if(value!==undefined) n.textContent=value; if(cls)n.className=cls; return n; }
function feedback(node, message, error=false){node.textContent=message;node.classList.toggle("error",error);}
function model(){const value=$("#model").value.trim();if(!value)throw new Error("Укажите идентификатор модели RouterAI.");return value;}
async function api(path, body){const options=body===undefined?{}:{method:"POST",body:body instanceof FormData?body:JSON.stringify(body),headers:body instanceof FormData?{}:{"Content-Type":"application/json"}}; const res=await fetch("/api"+path,options);let data;try{data=await res.json();}catch{throw new Error("Сервер вернул некорректный ответ.");}if(!res.ok)throw Object.assign(new Error(data.error||"Ошибка сервера."),{metrics:data.metrics});return data;}
function busy(form,on){form.querySelectorAll("button,input,textarea,select").forEach(n=>n.disabled=on);}
document.querySelectorAll(".nav[data-tab]").forEach(n=>n.addEventListener("click",()=>{const tab=n.dataset.tab;document.querySelectorAll(".nav,.panel").forEach(x=>x.classList.remove("active"));n.classList.add("active");$("#"+tab).classList.add("active");$("#page-title").textContent=pages[tab][0];$("#page-description").textContent=pages[tab][1];}));
api("/health").then(x=>{const s=$("#connection");s.textContent=x.configured?"API-ключ настроен":"API-ключ не настроен";s.classList.toggle("ok",x.configured);}).catch(()=>$("#connection").textContent="Сервер недоступен");
let history=[];
function renderChat(){const target=$("#chat-history");target.replaceChildren();if(!history.length)target.append(el("p","Введите сообщение, чтобы начать диалог.","empty"));for(const msg of history){const box=el("div",undefined,"message "+msg.role);box.append(el("small",msg.role==="user"?"Вы":"LLM"),el("div",msg.content));target.append(box);}target.scrollTop=target.scrollHeight;}
$("#clear-chat").onclick=()=>{history=[];renderChat();feedback($("#chat-status"),"");};
$("#chat-form").onsubmit=async e=>{e.preventDefault();const form=e.currentTarget, status=$("#chat-status"), text=$("#chat-message").value.trim();if(!text)return;let added=false;try{const selected=model();history.push({role:"user",content:text});added=true;renderChat();busy(form,true);$("#clear-chat").disabled=true;feedback(status,"Ожидание ответа…");const data=await api("/chat",{model:selected,messages:history});history.push({role:"assistant",content:data.answer});$("#chat-message").value="";renderChat();feedback(status,data.metrics.seconds+" с · "+(data.metrics.total_tokens??"н/д")+" токенов");}catch(err){if(added){history.pop();renderChat();}feedback(status,err.message,true);}finally{busy(form,false);$("#clear-chat").disabled=false;}};
function renderResult(target, data){
    target.replaceChildren();
    const r=data.result;
    target.append(el("span",labels[r.status], "status "+r.status),el("p",r.conclusion));
    if(r.missing_information)target.append(el("p","Недостающие сведения: "+r.missing_information));
    const stages=data.stages||[], verification=stages.at(-1);
    if(verification?.status==="fallback"){
        target.append(el("p","Критическая проверка не завершена. Показан первичный результат без проверки.","feedback error"));
    }else if(verification?.status==="verified"){
        target.append(el("p","Критическая проверка завершена"+(verification.data.status_changed?"; статус изменён.":"; исходный статус подтверждён."),"hint"));
    }
    for(const c of r.contradictions){
        const b=el("div",undefined,"evidence");
        b.append(el("strong",c.base_law_article),el("p","Базовый закон: «"+c.base_law_fragment+"»"),el("p","Новый абзац: «"+c.new_law_fragment+"»"),el("p",c.explanation));
        target.append(b);
    }
    if(data.metrics){
        const m=el("div",undefined,"metric-line");
        for(const value of [data.metrics.seconds+" с",data.metrics.calls+" LLM-вызов(а)",(data.metrics.total_tokens??"н/д")+" токенов",(data.metrics.retries??0)+" повторов"])m.append(el("span",value));
        target.append(m);
        renderAttempts(target,data.metrics.attempts);
    }
    for(const stage of stages){
        const d=el("details");
        d.append(el("summary",stage.name),el("pre",JSON.stringify(stage.data,null,2)));
        target.append(d);
    }
    const json=el("details");json.append(el("summary","JSON результата"),el("pre",JSON.stringify(r,null,2)));target.append(json);
}
document.querySelectorAll(".analyze-form").forEach(form=>form.onsubmit=async e=>{e.preventDefault();const status=$(".feedback",form),target=$(".analysis-result",form.closest(".analysis-layout"));try{const data=new FormData(form);data.set("model",model());busy(form,true);feedback(status,"Выполняется анализ…");target.replaceChildren(el("p","Ожидание результата…","empty"));const result=await api("/"+form.dataset.method,data);renderResult(target,result);feedback(status,"Анализ завершён.");}catch(err){feedback(status,err.message,true);target.replaceChildren(el("p","Не удалось выполнить анализ.","empty"));renderAttempts(target,err.metrics?.attempts);}finally{busy(form,false);}});
let cases=[], rows=[], currentModel="";
const methods=["one_shot","workflow"];
function renderCases(){
    const list=$("#cases");list.replaceChildren();
    for(const c of cases){
        const row=rows.find(x=>x.id===c.id), d=el("details");
        d.append(el("summary",c.id+" · "+labels[c.expected]+(row?" · выполнен":"")),el("p","Базовый закон: "+c.base_law),el("p","Новый абзац: "+c.paragraph),el("p","Эталон: "+c.reason));
        if(row){
            const g=el("div",undefined,"case-grid");
            for(const method of methods){
                const run=row[method], b=el("div");
                b.append(el("strong",method==="one_shot"?"One-shot":"Workflow"));
                if(run.success){
                    b.append(el("p",labels[run.result.status]),el("p",run.result.conclusion));
                    if(run.verification_status==="fallback"){
                        b.append(el("p","Проверка не завершена: "+(run.stages?.at(-1)?.data?.error||"возвращён первичный ответ"),"feedback error"));
                    }else if(run.verification_status==="verified"){
                        const first=run.stages?.[0]?.data?.status;
                        b.append(el("p",first===run.result.status?"Критическая проверка: статус не изменён.":"Критическая проверка: "+labels[first]+" → "+labels[run.result.status],"hint"));
                    }
                    for(const evidence of run.result.contradictions)b.append(el("p",evidence.base_law_article+" — "+evidence.explanation));
                }else{b.append(el("p",run.error,"feedback error"));}
                g.append(b);
            }
            d.append(g);
        }
        list.append(d);
    }
}
function renderSummary(report){const target=$("#metrics-table");target.replaceChildren();const metrics=[["success_rate","Доля успешных выполнений",v=>(v*100).toFixed(1)+"%"],["accuracy","Accuracy",v=>(v*100).toFixed(1)+"%"],["seconds","Среднее время (с)",v=>v.toFixed(2)],["calls","Среднее число вызовов",v=>v.toFixed(2)],["total_tokens","Средний расход токенов",v=>v.toFixed(0)],["cost","Средняя стоимость (данные API)",v=>v.toFixed(6)]];for(const [key,name,fmt] of metrics){const tr=el("tr");tr.append(el("td",name));for(const method of methods){const v=report.summary[method][key];tr.append(el("td",v==null?"—":fmt(v)));}target.append(tr);} }
async function saveReport(){const data=await api("/benchmark/report",{model:currentModel,rows});renderSummary(data.report);feedback($("#benchmark-status"),"Сохранено: "+data.filename+"\nРазличающиеся статусы: "+(data.report.differences.join(", ")||"нет")); }
api("/benchmark/cases").then(data=>{cases=data.cases;renderCases();}).catch(err=>feedback($("#benchmark-status"),err.message,true));
$("#run-benchmark").onclick=async()=>{const button=$("#run-benchmark"),status=$("#benchmark-status");try{currentModel=model();if(!cases.length)throw new Error("Не удалось загрузить тестовый набор.");if(!confirm("Запустить до 30 платных запросов RouterAI?"))return;button.disabled=true;rows=[];renderCases();$("#metrics-table").replaceChildren();$("#progress").style.width="0%";for(const c of cases){feedback(status,"Тест "+(rows.length+1)+" из "+cases.length+" · "+c.id);rows.push(await api("/benchmark/case",{model:currentModel,case_id:c.id}));$("#progress").style.width=100*rows.length/cases.length+"%";renderCases();}await saveReport();}catch(err){feedback(status,err.message,true);}finally{button.disabled=false;}};

function renderAttempts(target, attempts){
    if(!attempts?.length)return;
    const details=el("details");
    details.append(el("summary","История генерации ("+attempts.length+" попыток)"));
    for(const a of attempts){
        const stage=a.stage==="verification"?"Проверка":"Первичный анализ";
        details.append(el("p",stage+" · попытка "+a.attempt+" · "+a.mode+(a.injected?" · ошибка внесена искусственно":"")));
        details.append(el("p","JSON: "+(a.json_valid?"да":"нет")+" · Pydantic: "+(a.pydantic_valid?"да":"нет")+" · проверка источников: "+(a.business_valid?"да":"нет"),"hint"));
        if(a.error)details.append(el("p",a.error,"feedback error"));
        if(a.feedback)details.append(el("pre",a.feedback));
    }
    target.append(details);
}
const structuredRows=[];
function renderStructuredRow(row){
    const d=el("details");
    d.append(el("summary",row.id+" · "+labels[row.expected]),el("p",row.base_law),el("p",row.paragraph),el("p","Эталон: "+row.reason));
    const g=el("div",undefined,"case-grid");
    for(const key of ["prompt_only","json_schema"]){
        const run=row[key], b=el("div");
        b.append(el("strong",key==="prompt_only"?"Prompt-only":"JSON Schema"));
        b.append(el("p",run.success?labels[run.result.status]:run.error,run.success?"":"feedback error"));
        renderAttempts(b,run.metrics.attempts);
        if(run.success)b.append(el("pre",JSON.stringify(run.result,null,2)));
        g.append(b);
    }
    d.append(g);$("#structured-cases").append(d);
}
function structuredSummary(report){
    const target=$("#structured-metrics");target.replaceChildren();
    const pct=v=>(v*100).toFixed(1)+"%", num=v=>v.toFixed(2);
    for(const [label,format] of [
        ["Доля корректных JSON",s=>pct(s.first_json_rate)+" → "+pct(s.final_json_rate)],
        ["Доля ответов, прошедших Pydantic",s=>pct(s.first_pydantic_rate)+" → "+pct(s.final_pydantic_rate)],
        ["Количество повторов",s=>String(s.retries)],
        ["Среднее время (с)",s=>s.seconds==null?"—":num(s.seconds)],
        ["Средний расход токенов",s=>s.total_tokens==null?"—":s.total_tokens.toFixed(0)],
    ]){
        const tr=el("tr");tr.append(el("td",label));
        for(const keyMode of ["prompt_only","json_schema"]){
            tr.append(el("td",format(report.summary[keyMode])));
        }
        target.append(tr);
    }
}
$("#run-structured").onclick=async()=>{
    const btn=$("#run-structured"), status=$("#structured-status");
    try{
        const selected=model();
        if(!cases.length)throw new Error("Тестовый набор не загружен.");
        if(!confirm("Запустить до 60 платных запросов RouterAI?"))return;
        btn.disabled=true;
        structuredRows.length=0;$("#structured-cases").replaceChildren();$("#structured-metrics").replaceChildren();
        $("#structured-progress").style.width="0%";
        for(const c of cases){
            feedback(status,"Пример "+(structuredRows.length+1)+" из "+cases.length);
            const row=await api("/structured/case",{model:selected,case_id:c.id});
            structuredRows.push(row);renderStructuredRow(row);
            $("#structured-progress").style.width=(100*structuredRows.length/cases.length)+"%";
        }
        const data=await api("/structured/report",{model:selected,rows:structuredRows});
        structuredSummary(data.report);feedback(status,"Отчёт сохранён: "+data.filename);
    }catch(err){feedback(status,err.message,true);}
    finally{btn.disabled=false;}
};
$("#validate-fixtures").onclick=async()=>{
    const btn=$("#validate-fixtures"), target=$("#fixture-results");btn.disabled=true;
    try{
        const {fixtures}=await api("/structured/fixtures");target.replaceChildren();
        for(const f of fixtures){
            const d=el("details");
            d.append(el("summary",f.id+" · "+(f.matches_expected?"ожидаемое поведение":"неожиданный результат")),
                     el("pre",f.raw),el("p",f.error||"Pydantic принял структуру."));
            if(f.note)d.append(el("p",f.note));
            target.append(d);
        }
    }catch(err){target.replaceChildren(el("p",err.message,"feedback error"));}
    finally{btn.disabled=false;}
};
async function retryDemo(simulated){
    const target=$("#demo-results"), buttons=[$("#demo-live"),$("#demo-simulated")];
    try{
        const body={scenario:$("#retry-scenario").value,simulated,mode:$("#demo-mode").value};
        if(!simulated){body.model=model();if(!confirm("Запустить управляемую демонстрацию (до 6 платных запросов)?"))return;}
        buttons.forEach(b=>b.disabled=true);
        target.replaceChildren(el("p","Выполняется сценарий…","hint"));
        const data=await api("/structured/demo",body);
        target.replaceChildren(el("p",data.simulated?"Локальная симуляция — не результаты LLM.":"Реальные вызовы LLM с управляемой подстановкой ошибок.","hint"));
        if(data.success){
            const output=el("div");renderResult(output,data);target.append(output);
        }else{
            target.append(el("p",data.error,"feedback error"));renderAttempts(target,data.metrics.attempts);
        }
    }catch(err){target.replaceChildren(el("p",err.message,"feedback error"));}
    finally{buttons.forEach(b=>b.disabled=false);}
}
$("#demo-live").onclick=()=>retryDemo(false);
$("#demo-simulated").onclick=()=>retryDemo(true);

Object.assign(pages,{
    documents:["Документы","Хранилище нормативных документов SQLite"],
    tools:["Tool Calling / MCP","Поиск и чтение документов с помощью инструментов LLM"],
    "tool-benchmark":["Сравнение инструментов","ДЗ №3: прямые вызовы и MCP"]
});
async function refreshDocuments(){
    const {documents}=await api("/documents");
    const table=$("#documents-table");table.replaceChildren();
    if(!documents.length){const tr=el("tr"),td=el("td","Документы ещё не загружены","empty");td.colSpan=5;tr.append(td);table.append(tr);}
    for(const doc of documents){
        const tr=el("tr"),cell=el("td"),button=el("button","Открыть","secondary");
        button.onclick=async()=>{
            const target=$("#document-view");target.replaceChildren(el("p","Загрузка…","hint"));
            try{const data=await api("/documents/"+doc.id);target.replaceChildren(el("h2",data.document.title),el("pre",data.document.text));}
            catch(err){target.replaceChildren(el("p",err.message,"feedback error"));}
        };
        cell.append(button);tr.append(el("td",doc.id),el("td",doc.title),el("td",doc.filename),el("td",doc.articles),cell);table.append(tr);
    }
    document.querySelectorAll(".saved-document").forEach(select=>{
        const previous=select.value;
        select.replaceChildren(new Option("Загрузить новый DOCX",""));
        for(const doc of documents)select.add(new Option(doc.title+" (ID "+doc.id+")",String(doc.id)));
        select.value=documents.some(d=>String(d.id)===previous)?previous:"";
        const file=select.form.elements.docx;
        file.required=!select.value;
    });
}
document.querySelectorAll(".saved-document").forEach(select=>select.onchange=()=>{
    select.form.elements.docx.required=!select.value;
    if(select.value)select.form.elements.docx.value="";
});
$("#refresh-documents").onclick=()=>refreshDocuments().catch(err=>feedback($("#document-status"),err.message,true));
refreshDocuments().catch(err=>feedback($("#document-status"),err.message,true));
$("#document-upload").onsubmit=async e=>{
    e.preventDefault();const form=e.currentTarget,status=$("#document-status");
    try{const data=new FormData(form);busy(form,true);feedback(status,"Сохранение…");
        const result=await api("/documents",data);form.reset();await refreshDocuments();feedback(status,"Документ сохранён, ID "+result.id+".");
    }catch(err){feedback(status,err.message,true);}finally{busy(form,false);}
};
function renderToolRun(target,run){
    if(run.error)target.append(el("p",run.error,"feedback error"));
    if(run.answer)target.append(el("p",run.answer,"tool-answer"));
    const m=run.metrics;target.append(el("p",m.seconds+" с · "+m.calls+" вызовов инструментов · "+m.llm_calls+" вызовов LLM · "+m.errors+" ошибок","hint"));
    for(const [i,call] of run.trace.entries()){
        const d=el("details");d.append(el("summary",(i+1)+". "+call.tool+(call.result.ok?" — успешно":" — ошибка")),
            el("pre",JSON.stringify(call.arguments,null,2)),el("pre",JSON.stringify(call.result,null,2)));target.append(d);
    }
}
$("#tools-form").onsubmit=async e=>{
    e.preventDefault();const form=e.currentTarget,status=$("#tools-status"),target=$("#tools-result");
    try{const data=Object.fromEntries(new FormData(form));data.model=model();busy(form,true);feedback(status,"Выполняется запрос…");target.replaceChildren();
        const run=await api("/tools/chat",data);renderToolRun(target,run);feedback(status,run.success?"Выполнено.":"Не завершено.",!run.success);
    }catch(err){feedback(status,err.message,true);}finally{busy(form,false);}
};
const toolModes=["direct","mcp"];
let toolCases=[],toolRows=[];
function renderToolCases(){
    const target=$("#tool-cases");target.replaceChildren();
    for(const c of toolCases){
        const d=el("details"),row=toolRows.find(r=>r.id===c.id);
        d.append(el("summary",c.id+" · "+c.query),el("p","Ожидаемые факты: "+c.facts.join(", "),"hint"));
        if(row){const g=el("div",undefined,"case-grid");for(const mode of toolModes){
            const box=el("div"),run=row[mode];box.append(el("strong",mode==="direct"?"Tool Calling":"MCP"));
            if(run){box.append(el("p","Выбор инструментов: "+(run.correct_tools?"верно":"неверно")+" · задача: "+(run.task_success?"решена":"не решена")));renderToolRun(box,run);}
            g.append(box);
        }d.append(g);}target.append(d);
    }
}
api("/tools/cases").then(data=>{toolCases=data.cases;renderToolCases();}).catch(err=>feedback($("#tool-benchmark-status"),err.message,true));
function renderToolMetrics(report){
    const target=$("#tool-metrics");target.replaceChildren();
    const pct=v=>(v*100).toFixed(1)+"%";
    for(const [key,label,fmt] of [
        ["correct_tools","Корректность выбора инструментов и аргументов",pct],
        ["success_rate","Доля успешно решённых задач",pct],
        ["calls","Среднее число вызовов инструментов",v=>v.toFixed(2)],
        ["seconds","Среднее время (с)",v=>v.toFixed(2)],
        ["errors","Количество ошибок",String]]){
        const tr=el("tr");tr.append(el("td",label));for(const mode of toolModes)tr.append(el("td",fmt(report.summary[mode][key])));target.append(tr);
    }
    $("#tool-conclusion").textContent=report.conclusion;
}
$("#run-tool-benchmark").onclick=async()=>{
    const btn=$("#run-tool-benchmark"),status=$("#tool-benchmark-status");
    try{const selected=model();if(!toolCases.length)throw new Error("Примеры не загружены.");
        if(!confirm("Запустить 10 тестовых задач (до 60 запросов RouterAI)?"))return;
        btn.disabled=true;toolRows=[];$("#tool-progress").style.width="0%";$("#tool-metrics").replaceChildren();$("#tool-conclusion").textContent="";renderToolCases();
        let count=0;
        for(const c of toolCases){const row={id:c.id};toolRows.push(row);
            for(const mode of toolModes){feedback(status,c.id+" · "+mode+" ("+(count+1)+"/10)");row[mode]=await api("/tools/case",{model:selected,case_id:c.id,mode});
                count++;$("#tool-progress").style.width=(count*10)+"%";renderToolCases();}
        }
        const result=await api("/tools/report",{model:selected,rows:toolRows});renderToolMetrics(result.report);feedback(status,"Отчёт сохранён: "+result.filename);
    }catch(err){feedback(status,err.message,true);}finally{btn.disabled=false;}
};
$("#run-tool-security").onclick=async()=>{
    const btn=$("#run-tool-security"),target=$("#tool-security-results");btn.disabled=true;target.replaceChildren(el("p","Проверка…","hint"));
    try{const {rows,filename}=await api("/tools/security");target.replaceChildren(el("p","Отчёт сохранён: "+filename,"hint"));
        for(const row of rows){const d=el("details");d.append(el("summary",row.mode+" · "+row.title+" — "+(row.blocked?"заблокировано":"проверка не пройдена")),
            el("pre",row.tool+" "+JSON.stringify(row.arguments)),el("pre",JSON.stringify(row.result,null,2)));target.append(d);}
    }catch(err){target.replaceChildren(el("p",err.message,"feedback error"));}finally{btn.disabled=false;}
};

