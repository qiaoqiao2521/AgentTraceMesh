const $ = id => document.getElementById(id);
const state = {project:null, view:'tree', selected:'', request:0};
const palette = ['var(--primary)','var(--emerald)','var(--amber)','var(--rose)'];
const signals = {tool_record:'工具写入/编辑记录（未核实成功）',inferred:'推断或未知',remote_record:'远程记录（主机未确认）'};
const scopes = {project:'项目内',outside:'项目外',remote:'远程',unresolved:'路径不明'};
const categories = {memory:'项目记忆相关文件',artifact:'文档与媒体成果',work_file:'工作文件'};
function el(tag,text='',cls=''){const n=document.createElement(tag);n.textContent=text;if(cls)n.className=cls;return n;}
function fmt(n){return n==null?'未知':Number(n).toLocaleString('zh-CN');}
function agentLabel(key){return state.project?.agents.find(a=>a.key===key)?.label||key;}
function agentColor(key){const i=state.project.agents.findIndex(a=>a.key===key);return i>=0&&i<palette.length?palette[i]:'var(--muted)';}
function fileColor(f){const keys=f.agents.filter(a=>a.signals.includes('tool_record')).map(a=>a.key);return keys.length===1?agentColor(keys[0]):'var(--muted)';}
function dot(color){const d=el('i','','asset-dot');d.style.setProperty('--agent-color',color);return d;}
function stat(label,value,sub){const d=el('div','','kpi-card');d.append(el('span',label,'kpi-label'),el('strong',fmt(value),'kpi-value'),el('span',sub,'kpi-sub'));return d;}
async function api(id=''){const q=new URLSearchParams({project_id:id,archives:$('assetArchives').checked?'1':'0'});const r=await fetch('/api/reuse/project-assets?'+q);const data=await r.json();if(!r.ok)throw Error(data.error||'HTTP '+r.status);return data;}
function coverage(c){
 const parts=[c.readable_stores+'/'+c.discovered_stores+' 个已发现来源可读'];
 if(c.unsupported_sources.length)parts.push('未覆盖：'+c.unsupported_sources.join('、'));
 if(c.errors.length)parts.push(c.errors.length+' 个读取阶段失败');
 if(c.project_list_limited)parts.push('项目列表达到上限');
 if(c.recordings_limited)parts.push('录制统计为有界样本');
 if(c.store_limit_reached)parts.push('来源达到上限');
 if(c.file_metadata_missing)parts.push(c.file_metadata_missing+' 条录制无文件元数据');
 if(c.footprints_omitted)parts.push(c.footprints_omitted+' 条文件记录超限或不可读');
 if(c.files_limited)parts.push('文件数量达到上限');
 return parts.join(' · ');
}
async function loadProjects(){
 const request=++state.request, previous=$('assetProject').value;
 $('assetContent').hidden=true;$('assetStatus').textContent='正在读取项目索引…';
 try{
  const data=await api();if(request!==state.request)return;
  const picker=$('assetProject'), empty=el('option','选择项目');empty.value='';picker.replaceChildren(empty);
  for(const p of data.projects){const o=el('option',p.name+' · '+p.path);o.value=p.id;picker.append(o);}
  const requested=new URLSearchParams(location.search).get('project_id');
  if(!previous&&requested){picker.value=data.projects.some(p=>p.id===requested)?requested:'';if(!picker.value){$('assetStatus').textContent='指定项目的历史索引不可用 · '+coverage(data.coverage);return;}}
  else picker.value=data.projects.some(p=>p.id===previous)?previous:(data.projects[0]?.id||'');
  $('assetStatus').textContent=coverage(data.coverage);
  if(picker.value)await loadProject();else $('assetStatus').textContent+=' · 暂无已绑定项目';
 }catch(e){if(request===state.request)$('assetStatus').textContent='读取失败：'+e.message;}
}
async function loadProject(){
 const id=$('assetProject').value, request=++state.request;
 $('assetContent').hidden=true;state.project=null;state.selected='';
 $('assetDetail').replaceChildren(el('p','选择文件查看来源及会话证据。','muted'));
 if(!id){$('assetStatus').textContent='请选择项目';return;}
 $('assetStatus').textContent='正在汇总项目资产…';
 try{
  const data=await api(id);if(request!==state.request)return;
  state.project=data.project;$('assetStatus').textContent=(data.demo?'演示数据 · ':'')+coverage(data.coverage);
  if(state.project){renderProject();$('assetContent').hidden=false;}
 }catch(e){if(request===state.request)$('assetStatus').textContent='读取失败：'+e.message;}
}
function renderProject(){
 const p=state.project, local=p.files.filter(f=>f.scope==='project'&&f.signals.includes('tool_record'));
 $('assetStats').replaceChildren(stat('历史录制',p.recordings,'非独立验收任务数'),
  stat('已记录 Token',p.tokens,p.token_recordings+'/'+p.recordings+' 条录制有数据'),
  stat('项目内工具文件',local.length,'未核实写入成功'),
  stat('记忆 / 成果文件',local.filter(f=>f.category!=='work_file').length,'项目内工具记录子集'));
 const max=Math.max(1,...p.agents.map(a=>a.recordings));
 $('assetAgents').replaceChildren();$('assetLegend').replaceChildren();
 for(const a of p.agents){
  const row=el('div','','asset-agent'),bar=el('div','','asset-bar'),fill=el('span');
  fill.style.width=100*a.recordings/max+'%';fill.style.setProperty('--agent-color',agentColor(a.key));bar.append(fill);
  row.append(el('strong',a.label),bar,el('div',fmt(a.recordings)+' 条录制 · '+fmt(a.tokens)+' Token ('+a.token_recordings+'/'+a.recordings+') · '+a.tool_files+' 工具文件 / '+a.inferred_files+' 推断 / '+a.remote_files+' 远程'));
  $('assetAgents').append(row);
  const legend=el('span','','asset-legend');legend.append(dot(agentColor(a.key)),el('span',a.label));$('assetLegend').append(legend);
 }
 $('assetLegend').append(el('span','灰色：多 Agent、推断或超出四色图例；以详情为准'));
 renderFiles();
}
function selectedFiles(){
 if(!state.project)return [];
 const q=$('assetFilter').value.trim().toLowerCase(), cat=$('assetCategory').value, sig=$('assetSignal').value;
 return state.project.files.filter(f=>(!cat||f.category===cat)&&(!sig||f.signals.includes(sig))&&(!q||(f.path+' '+f.agents.map(a=>agentLabel(a.key)).join(' ')).toLowerCase().includes(q)));
}
function folder(f){const parts=f.path.split('/');return scopes[f.scope]+' / '+(parts.length>1?parts.slice(0,-1).join('/')||'/':'根目录');}
function fileButton(f,orbit=false){
 const b=el('button','',orbit?'asset-node':'asset-file');b.type='button';b.dataset.assetId=f.id;
 b.title=f.path+' · '+f.signals.map(s=>signals[s]).join(' / ');b.setAttribute('aria-label',b.title);b.setAttribute('aria-pressed',String(state.selected===f.id));
 b.style.setProperty('--agent-color',fileColor(f));
 if(!orbit)b.append(dot(fileColor(f)),el('span',f.path+' · '+f.agents.map(a=>agentLabel(a.key)).join(' / ')));
 b.addEventListener('click',()=>selectFile(f));return b;
}
function renderFiles(){
 const files=selectedFiles(), groups=new Map(), tree=$('assetTree'), orbit=$('assetOrbit');
 tree.hidden=state.view!=='tree';orbit.hidden=state.view!=='orbit';
 $('assetTreeBtn').setAttribute('aria-pressed',String(!tree.hidden));$('assetOrbitBtn').setAttribute('aria-pressed',String(!orbit.hidden));
 $('assetViewStatus').textContent=files.length+' 个历史文件条目'+(state.view==='orbit'&&files.length>90?' · 星图显示前 90 个，文件树保留全部已加载条目':'');
 if(!files.length){tree.replaceChildren(el('p','没有匹配的文件记录。','muted'));orbit.replaceChildren(el('p','没有匹配的文件记录。','muted'));return;}
 if(state.view==='tree'){
  tree.replaceChildren();
  for(const f of files){const k=folder(f);if(!groups.has(k))groups.set(k,[]);groups.get(k).push(f);}
  for(const [name,items] of groups){const d=el('details','','asset-folder');d.open=groups.size<=4;d.append(el('summary',name+' · '+items.length));for(const f of items)d.append(fileButton(f));tree.append(d);}
 }else{
  const map=el('div','','asset-map');for(const size of [30,56,84]){const ring=el('div','','asset-ring');ring.style.width=size+'%';ring.style.height=size+'%';map.append(ring);}
  map.append(el('div',state.project.name,'asset-center'));
  const ordered=files.slice(0,90).sort((a,b)=>folder(a).localeCompare(folder(b))||a.path.localeCompare(b.path)),caps=[15,30,45],radii=[15,28,42];let at=0;
  for(let r=0;r<3&&at<ordered.length;r++){const count=Math.min(caps[r],ordered.length-at);for(let j=0;j<count;j++){
   const b=fileButton(ordered[at++],true),angle=2*Math.PI*j/count-Math.PI/2+r*.12;b.style.left=(50+radii[r]*Math.cos(angle))+'%';b.style.top=(50+radii[r]*Math.sin(angle))+'%';map.append(b);
  }}
  orbit.replaceChildren(map);
 }
}
function selectFile(f){
 state.selected=f.id;for(const b of [...$('assetTree').querySelectorAll('button'),...$('assetOrbit').querySelectorAll('button')])b.setAttribute('aria-pressed',String(b.dataset.assetId===f.id));
 const detail=$('assetDetail');
 detail.replaceChildren(el('h2',f.path),el('p',scopes[f.scope]+' · '+categories[f.category],'muted'),
  el('p',f.signals.map(s=>signals[s]).join(' / ')),el('p','工具记录：编辑 '+f.recorded_edits+' 次，写入 '+f.recorded_writes+' 次；当前文件未核验。','muted'),
  el('p','归因：'+f.agents.map(a=>agentLabel(a.key)+'（'+a.signals.map(s=>signals[s]).join(' / ')+'）').join('；')),el('h3','来源记录 '+f.refs.length+' / '+f.ref_count));
 for(const ref of f.refs){const a=el('a',agentLabel(ref.agent)+' · '+(ref.title||ref.session_id)+' · '+signals[ref.signal],'asset-ref');a.href='/studio?'+new URLSearchParams({tab:'search',store_key:ref.store_key,session:ref.session_id});detail.append(a);}
}
$('assetProject').addEventListener('change',loadProject);
$('assetReload').addEventListener('click',loadProjects);
$('assetArchives').addEventListener('change',loadProjects);
$('assetTreeBtn').addEventListener('click',()=>{state.view='tree';renderFiles();});
$('assetOrbitBtn').addEventListener('click',()=>{state.view='orbit';renderFiles();});
for(const id of ['assetFilter','assetCategory','assetSignal'])$(id).addEventListener(id==='assetFilter'?'input':'change',renderFiles);
loadProjects();
