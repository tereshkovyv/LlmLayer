const $ = (selector, root = document) => root.querySelector(selector);
const labels = {contradiction:"Обнаружено противоречие",no_contradiction:"Противоречий не обнаружено",insufficient_information:"Недостаточно информации"};
const pages = {chat:["Чат с LLM","Диалог с языковой моделью"],"one-shot":["One-shot","Анализ закона одним запросом"],workflow:["Workflow","Первичный анализ и критическая проверка заключения"],benchmark:["Тестирование","Экспериментальное сравнение качества и затрат"]};
function el(tag, value, cls) { const n=document.createElement(tag); if(value!==undefined) n.textContent=value; if(cls)n.className=cls; return n; }
function feedback(node, message, error=false){node.textContent=message;node.classList.toggle("error",error);}
function model(){const value=$("#model").value.trim();if(!value)throw new Error("Укажите идентификатор модели RouterAI.");return value;}
async function api(path, body){const options=body===undefined?{}:{method:"POST",body:body instanceof FormData?body:JSON.stringify(body),headers:body instanceof FormData?{}:{"Content-Type":"application/json"}}; const res=await fetch("/api"+path,options);let data;try{data=await res.json();}catch{throw new Error("Сервер вернул некорректный ответ.");}if(!res.ok)throw new Error(data.error||"Ошибка сервера.");return data;}
function busy(form,on){form.querySelectorAll("button,input,textarea").forEach(n=>n.disabled=on);}
document.querySelectorAll(".nav").forEach(n=>n.addEventListener("click",()=>{const tab=n.dataset.tab;document.querySelectorAll(".nav,.panel").forEach(x=>x.classList.remove("active"));n.classList.add("active");$("#"+tab).classList.add("active");$("#page-title").textContent=pages[tab][0];$("#page-description").textContent=pages[tab][1];}));
api("/health").then(x=>{const s=$("#connection");s.textContent=x.configured?"API-ключ настроен":"API-ключ не настроен";s.classList.toggle("ok",x.configured);}).catch(()=>$("#connection").textContent="Сервер недоступен");
let history=[];
function renderChat(){const target=$("#chat-history");target.replaceChildren();if(!history.length)target.append(el("p","Введите сообщение, чтобы начать диалог.","empty"));for(const msg of history){const box=el("div",undefined,"message "+msg.role);box.append(el("small",msg.role==="user"?"Вы":"LLM"),el("div",msg.content));target.append(box);}target.scrollTop=target.scrollHeight;}
$("#clear-chat").onclick=()=>{history=[];renderChat();feedback($("#chat-status"),"");};
$("#chat-form").onsubmit=async e=>{e.preventDefault();const form=e.currentTarget, status=$("#chat-status"), text=$("#chat-message").value.trim();if(!text)return;let added=false;try{const selected=model();history.push({role:"user",content:text});added=true;renderChat();busy(form,true);$("#clear-chat").disabled=true;feedback(status,"Ожидание ответа…");const data=await api("/chat",{model:selected,messages:history});history.push({role:"assistant",content:data.answer});$("#chat-message").value="";renderChat();feedback(status,data.metrics.seconds+" с · "+(data.metrics.total_tokens??"н/д")+" токенов");}catch(err){if(added){history.pop();renderChat();}feedback(status,err.message,true);}finally{busy(form,false);$("#clear-chat").disabled=false;}};
function renderResult(target, data){
    target.replaceChildren();
    const r=data.result;
    target.append(el("span",labels[r.status], "status "+r.status),el("p",r.conclusion));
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
        for(const value of [data.metrics.seconds+" с",data.metrics.calls+" LLM-вызов(а)",(data.metrics.total_tokens??"н/д")+" токенов"])m.append(el("span",value));
        target.append(m);
    }
    for(const stage of stages){
        const d=el("details");
        d.append(el("summary",stage.name),el("pre",JSON.stringify(stage.data,null,2)));
        target.append(d);
    }
    const json=el("details");json.append(el("summary","JSON результата"),el("pre",JSON.stringify(r,null,2)));target.append(json);
}
document.querySelectorAll(".analyze-form").forEach(form=>form.onsubmit=async e=>{e.preventDefault();const status=$(".feedback",form),target=$(".analysis-result",form.closest(".analysis-layout"));try{const data=new FormData(form);data.set("model",model());busy(form,true);feedback(status,"Выполняется анализ…");target.replaceChildren(el("p","Ожидание результата…","empty"));const result=await api("/"+form.dataset.method,data);renderResult(target,result);feedback(status,"Анализ завершён.");}catch(err){feedback(status,err.message,true);target.replaceChildren(el("p","Не удалось выполнить анализ.","empty"));}finally{busy(form,false);}});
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
                    const label=el("label","Оценка обоснования"), sel=el("select");
                    for(const [v,t] of [["","Не оценено"],["0","0 — неверно"],["1","1 — частично"],["2","2 — верно"]]){
                        const opt=el("option",t);opt.value=v;sel.append(opt);
                    }
                    sel.value=run.explanation_score??"";sel.onchange=()=>run.explanation_score=sel.value===""?null:Number(sel.value);
                    label.append(sel);b.append(label);
                }else{b.append(el("p",run.error,"feedback error"));}
                g.append(b);
            }
            d.append(g);
        }
        list.append(d);
    }
}
function renderSummary(report){const target=$("#metrics-table");target.replaceChildren();const metrics=[["success_rate","Доля успешных выполнений",v=>(v*100).toFixed(1)+"%"],["verification_rate","Доля завершённых критических проверок",v=>(v*100).toFixed(1)+"%"],["fallback_count","Возврат к первичному ответу (число случаев)",v=>v.toFixed(0)],["accuracy","Accuracy",v=>(v*100).toFixed(1)+"%"],["macro_f1","Macro F1",v=>v.toFixed(3)],["explanation_score","Оценка обоснования (0–2)",v=>v.toFixed(2)],["seconds","Среднее время (с)",v=>v.toFixed(2)],["calls","Среднее число вызовов",v=>v.toFixed(2)],["total_tokens","Средний расход токенов",v=>v.toFixed(0)],["cost","Средняя стоимость (данные API)",v=>v.toFixed(6)]];for(const [key,name,fmt] of metrics){const tr=el("tr");tr.append(el("td",name));for(const method of methods){const v=report.summary[method][key];tr.append(el("td",v==null?"—":fmt(v)));}target.append(tr);} }
async function saveReport(){const data=await api("/benchmark/report",{model:currentModel,rows});renderSummary(data.report);feedback($("#benchmark-status"),"Сохранено: "+data.filename+"\nРазличающиеся статусы: "+(data.report.differences.join(", ")||"нет")); }
api("/benchmark/cases").then(data=>{cases=data.cases;renderCases();}).catch(err=>feedback($("#benchmark-status"),err.message,true));
$("#run-benchmark").onclick=async()=>{const button=$("#run-benchmark"),status=$("#benchmark-status");try{currentModel=model();if(!cases.length)throw new Error("Не удалось загрузить тестовый набор.");if(!confirm("Запустить до 30 платных запросов RouterAI?"))return;button.disabled=true;$("#save-benchmark").hidden=true;rows=[];renderCases();$("#metrics-table").replaceChildren();$("#progress").style.width="0%";for(const c of cases){feedback(status,"Тест "+(rows.length+1)+" из "+cases.length+" · "+c.id);rows.push(await api("/benchmark/case",{model:currentModel,case_id:c.id}));$("#progress").style.width=100*rows.length/cases.length+"%";renderCases();}await saveReport();$("#save-benchmark").hidden=false;}catch(err){feedback(status,err.message,true);}finally{button.disabled=false;}};
$("#save-benchmark").onclick=async()=>{const b=$("#save-benchmark");b.disabled=true;try{await saveReport();}catch(err){feedback($("#benchmark-status"),err.message,true);}finally{b.disabled=false;}};

