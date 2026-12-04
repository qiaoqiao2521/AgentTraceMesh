const $=id=>document.getElementById(id);
const state={data:null,selected:null,sequence:0,busy:false};
const labels={active:'活跃',archived:'归档',superseded:'已替代',pin:'置顶',unpin:'取消置顶',archive:'归档',restore:'恢复',supersede:'标记被替代',offered:'召回提供',reviewed:'已审阅',applied:'实际采用',rejected:'明确拒绝',validated:'报告验证通过',failed:'报告验证失败'};
const el=(tag,value='',cls='')=>{const node=document.createElement(tag);node.textContent=value;if(cls)node.className=cls;return node;};
const number=n=>n==null?'未知':Number(n).toLocaleString('zh-CN');
const pct=n=>n==null?'未知':(100*n).toFixed(1)+'%';
function stat(label,value,sub){const d=el('div','','kpi-card');d.append(el('span',label,'kpi-label'),el('strong',value,'kpi-value'),el('span',sub,'kpi-sub'));return d;}
async function request(path,options){const response=await fetch(path,options);const data=await response.json();if(!response.ok)throw Error(data.error||'HTTP '+response.status);return data;}
async function load(){
 const sequence=++state.sequence,previous=state.selected?.id;
 $('knowledgeStatus').textContent='正在读取本地案例…';$('knowledgeContent').hidden=true;
 try{
  const query=new URLSearchParams(),project=$('knowledgeProject').value.trim();
  if(project)query.set('project',project);
  const data=await request('/api/reuse/knowledge?'+query);
  if(sequence!==state.sequence)return;
  state.data=data;
  $('knowledgeStatus').textContent=(data.partial?'部分结果 · ':'')+data.items.length+' 个本地案例'+(data.limited?' · 达到扫描上限':'')+(data.errors.length?' · '+data.errors.length+' 个案例不可读':'');
  render();
  const selected=data.items.find(i=>i.id===previous);
  if(selected)select(selected);else resetDetail();
  $('knowledgeContent').hidden=false;
 }catch(e){if(sequence===state.sequence)$('knowledgeStatus').textContent='读取失败：'+e.message;}
}
function render(){
 const d=state.data,s=d.statuses,c=d.counts,r=d.rates;
 $('knowledgeStats').replaceChildren(stat('活跃案例',number(s.active),s.pinned+' 个置顶'),
 stat('归档 / 替代',number(s.archived+s.superseded),'归档 '+s.archived+' · 替代 '+s.superseded),
 stat('实际采用率',pct(r.application),c.applied+' / '+c.offered+' 个已追踪机会'),
 stat('采用后验证通过率',pct(r.validated_application),c.validated+' / '+c.applied+' 个采用机会'));
 const funnel=$('knowledgeFunnel');funnel.replaceChildren();
 for(const stage of ['offered','reviewed','applied','validated']){
  const row=el('div','','knowledge-funnel-row'),bar=el('div','','asset-bar'),fill=el('span');
  fill.style.width=(c.offered?100*c[stage]/c.offered:0)+'%';bar.append(fill);
  row.append(el('span',labels[stage]),bar,el('strong',number(c[stage])));funnel.append(row);
 }
 $('knowledgeRates').textContent='追踪任务 '+d.tracked_tasks+' · 至少采用一个案例的任务 '+d.tasks_with_application+' ('+pct(r.task_application)+') · 审阅后采用率 '+pct(r.application_after_review)+' · 拒绝 '+c.rejected+' · 报告验证失败 '+c.failed+' · 采用后尚未报告验证 '+(c.applied-c.validated-c.failed);
 renderList();
}
function renderList(){
 if(!state.data)return;
 const q=$('knowledgeFilter').value.trim().toLowerCase(),status=$('knowledgeFilterState').value;
 const rows=state.data.items.filter(i=>(!status||(status==='pinned'?i.pinned:i.status===status))&&(!q||(i.title+' '+i.project+' '+i.id).toLowerCase().includes(q)));
 const list=$('knowledgeList');list.replaceChildren();
 $('knowledgeListStatus').textContent=rows.length+' 个匹配案例';
 if(!rows.length)list.append(el('p','没有匹配的本地案例。内置示例不计入复用统计。','muted'));
 for(const i of rows){const b=el('button','','knowledge-list-item');b.type='button';b.dataset.caseId=i.id;b.setAttribute('aria-pressed',String(state.selected?.id===i.id));
  b.append(el('strong',i.title),el('span',labels[i.status]+(i.pinned?' · 置顶':'')+' · '+i.project,'muted'),el('span','召回 '+i.counts.offered+' / 采用 '+i.counts.applied+' / 验证 '+i.counts.validated,'knowledge-outcome'));
  b.addEventListener('click',()=>select(i));list.append(b);
 }
}
function resetDetail(){
 state.selected=null;$('knowledgeDetail').replaceChildren(el('p','选择案例查看维护记录和复用证据。','muted'));$('knowledgeActionForm').hidden=true;
}
function select(i){
 state.selected=i;
 for(const b of $('knowledgeList').querySelectorAll('button'))b.setAttribute('aria-pressed',String(b.dataset.caseId===i.id));
 const d=$('knowledgeDetail');d.replaceChildren(el('h2',i.title),el('p',i.id+' · '+labels[i.status]+(i.pinned?' · 置顶':''),'muted'));
 const a=el('a','打开完整问题案例与原始证据');a.href='/?'+new URLSearchParams({view:'cases',case:i.id});d.append(a);
 d.append(el('p','创建：'+(i.created_at||'未知（旧案例）')+'；最近维护/采用：'+(i.touched_at||'未知'),'muted'),
 el('p','内容修订 '+i.revision.slice(0,12)+'…','muted'));
 if(i.superseded_by)d.append(el('p','替代案例：'+i.superseded_by));
 d.append(el('h3','最近生命周期记录'));
 const timeline=el('ul');
 if(!i.transitions.length)timeline.append(el('li','没有维护记录','muted'));
 for(const t of i.transitions.slice().reverse())timeline.append(el('li',labels[t.action]+' · '+t.reason+' · '+t.at+(t.successor?' → '+t.successor:'')));
 d.append(timeline,el('h3','最近复用记录'));
 const uses=el('ul');
 if(!i.recent_opportunities.length)uses.append(el('li','尚无显式追踪记录','muted'));
 for(const o of i.recent_opportunities.slice().reverse()){
  const li=el('li','召回提供 · '+o.offered_at+' · 修订 '+o.revision.slice(0,12));
  const stages=el('ul');for(const e of o.stages)stages.append(el('li',labels[e.stage]+' · '+e.evidence));li.append(stages);uses.append(li);
 }
 d.append(uses);
 const actions=i.status==='active'?(i.pinned?['unpin']:['pin','archive','supersede']):['restore'];
 const picker=$('knowledgeAction');picker.replaceChildren();
 for(const action of actions){const option=el('option',labels[action]);option.value=action;picker.append(option);}
 picker.value=actions[0];$('knowledgeReason').value='';$('knowledgeSuccessor').value='';$('knowledgeActionStatus').textContent='';
 $('knowledgeActionForm').hidden=false;syncAction();
}
function syncAction(){const show=$('knowledgeAction').value==='supersede';$('knowledgeSuccessorLabel').hidden=!show;$('knowledgeSuccessor').required=show;}
$('knowledgeReload').addEventListener('click',load);
$('knowledgeProject').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();load();}});
$('knowledgeFilter').addEventListener('input',renderList);
$('knowledgeFilterState').addEventListener('change',renderList);
$('knowledgeAction').addEventListener('change',syncAction);
$('knowledgeActionForm').addEventListener('submit',async e=>{
 e.preventDefault();if(!state.selected||state.busy)return;
 const action=$('knowledgeAction').value,item=state.selected,body={case_id:item.id,action,reason:$('knowledgeReason').value,expected_revision:item.file_revision};
 if(action==='supersede')body.successor=$('knowledgeSuccessor').value.trim();
 state.busy=true;$('knowledgeSubmit').disabled=true;$('knowledgeActionStatus').textContent='保存中…';
 try{await request('/api/reuse/knowledge-lifecycle',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});await load();}
 catch(err){$('knowledgeActionStatus').textContent='保存失败：'+err.message+'。如有并发变更，请刷新后重试。';}
 finally{state.busy=false;$('knowledgeSubmit').disabled=false;}
});
load();
