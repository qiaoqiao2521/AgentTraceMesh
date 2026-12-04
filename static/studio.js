const $ = id => document.getElementById(id);

const TOPIC_DEFS = [
  {key: '', label: '🔥 全部领域'},
  {key: 'ai_agent', label: '🤖 AI Agent 与工具链'},
  {key: 'media_3d', label: '🎬 3D / Blender / 视觉'},
  {key: 'robotics', label: '🦾 具身 / ROS2 / 机器人'},
  {key: 'wechat_content', label: '✍️ 公众号与自媒体引擎'},
  {key: 'web_product', label: '🖥️ Web 工作台与应用'},
  {key: 'infra_ops', label: '🛠️ Linux 运维 / 云算力'},
];

const state = {
  tab: 'wechat',
  stores: [],
  wechatData: null,
  vaultCategory: 'focus_main',
  vaultQuery: '',
  selectedVaultId: '',
  searchTopic: '',
  searchOffset: 0,
  searchItems: [],
  radarTopic: '',
  radarData: null,
  drawer: {
    storeKey: '',
    sessionId: '',
    query: '',
    offset: 0,
    sessionMeta: null,
    messages: [],
  },
};

function el(tag, textContent = '', className = '') {
  const node = document.createElement(tag);
  if (textContent !== '' && textContent != null) node.textContent = String(textContent);
  if (className) node.className = className;
  return node;
}

function btn(label, onClick, className = 'btn-secondary') {
  const node = el('button', label, className);
  node.type = 'button';
  node.addEventListener('click', onClick);
  return node;
}

function fmtDate(msOrIso) {
  if (!msOrIso) return '时间未知';
  const d = new Date(msOrIso);
  if (!Number.isFinite(d.getTime())) return String(msOrIso);
  return d.toLocaleString('zh-CN', {month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit'});
}

let toastTimer = null;
function toast(msg) {
  const bar = $('toastBar');
  bar.textContent = msg;
  bar.hidden = false;
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { bar.hidden = true; }, 2800);
}

async function copyText(value, okMsg = '已复制到剪贴板') {
  try {
    await navigator.clipboard.writeText(value);
    toast(okMsg);
  } catch {
    toast('浏览器未允许自动复制，请手动全选复制');
  }
}

function downloadMd(filename, content) {
  const blob = new Blob([content], {type: 'text/markdown;charset=utf-8'});
  const url = URL.createObjectURL(blob);
  const a = el('a');
  a.href = url;
  a.download = filename;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function apiGet(path) {
  const resp = await fetch(path);
  const data = await resp.json();
  if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
  return data;
}

function setTab(tabName, updateUrl = true) {
  state.tab = ['wechat', 'search', 'radar'].includes(tabName) ? tabName : 'wechat';
  for (const key of ['wechat', 'search', 'radar']) {
    const cap = key[0].toUpperCase() + key.slice(1);
    const active = key === state.tab;
    $(`tab${cap}`).className = `studio-tab${active ? ' active' : ''}`;
    $(`tab${cap}`).setAttribute('aria-selected', String(active));
    $(`panel${cap}`).hidden = !active;
  }
  if (updateUrl && window.history?.replaceState) {
    const u = new URL(window.location.href);
    u.searchParams.set('tab', state.tab);
    window.history.replaceState(null, '', u.pathname + u.search);
  }
  if (state.tab === 'search' && !state.searchItems.length) runOmniSearch(false);
  if (state.tab === 'radar' && !state.radarData) loadRadar();
}

function buildExternalPromptPacket(slotKind, item) {
  const kindTitle = slotKind === 'big_tech'
    ? '公众号每日第 1 篇 · Google / OpenAI / Claude 官方更新工程拆解包'
    : '公众号每日第 2 篇 · HN / GitHub 爆炸新闻工程拆解包';
  return [
    `# ${kindTitle}`,
    `- **原始标题**：${item.title}`,
    `- **一手来源**：${item.source_name || '一手信源'}`,
    `- **原文链接**：${item.url}`,
    '',
    '## 写作结构要求（木乔工程拆解机 · 4 槽位）',
    '1. **痛点切入（撕掉公关包装）**：直接点明这次更新或爆款项目到底解决了开发者什么真问题，给具体版本号/日期。',
    '2. **核心机制与架构差量（Diff）**：相比旧方案改了哪一层？给出真实 CLI 命令、API 结构或关键设计对比表。',
    '3. **真实代价与翻车边界**：上下文开销、权限风险、硬件门槛或尚未解决的坑点。',
    '4. **开发者行动指南 + 5% 本机实战印章**：读者今天怎么最小成本试跑？拒绝一切 AI 腔套话。',
  ].join('\n');
}

function renderWechatStudio(data) {
  state.wechatData = data;
  const live = data.live_436 || {};
  const vault = data.experience_vault || {items: [], categories: [], total_all: 0, total_filtered: 0};

  const mainFocusTotal = vault.total_main_focus || vault.total_all;
  $('kpiVaultCount').textContent = `${mainFocusTotal} / ${vault.total_all} 篇`;
  $('kpi436Sub').textContent = live.status === 'online'
    ? `主号三赛道 47 篇 · 436 在线 (${fmtDate(live.collected_at)})`
    : '主号三赛道 47 篇就绪 · 436 隧道按需连接';
  $('vaultCountBadge').textContent = `${vault.total_filtered} / ${vault.total_all} 篇详案`;

  // Slot 1: Big Tech
  const s1 = $('slot1List');
  s1.replaceChildren();
  const s1Items = live.slot1_big_tech || [];
  if (!s1Items.length) {
    s1.append(el('p', live.status === 'online' ? '当前批次暂无大厂更新条目，可在 436 触发新一轮采集。' : '当前未检测到 127.0.0.1:8768 隧道；连接 436 后自动展示 Google / OpenAI / Claude 最新一手候选。', 'muted'));
  } else {
    for (const it of s1Items) {
      const card = el('div', '', 'feed-mini-card');
      const link = el('a', it.title);
      link.href = it.url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      const meta = el('div', '', 'feed-mini-meta');
      meta.append(
        el('span', it.source_name || 'Official'),
        btn('复制拆解指令', () => copyText(buildExternalPromptPacket('big_tech', it), '已复制第 1 篇大厂更新拆解包'), 'btn-tiny'),
      );
      card.append(link, meta);
      s1.append(card);
    }
  }

  // Slot 2: HN & GitHub Breaking
  const s2 = $('slot2List');
  s2.replaceChildren();
  const s2Items = live.slot2_hn_breaking || [];
  if (!s2Items.length) {
    s2.append(el('p', live.status === 'online' ? '当前批次暂无 HN/GitHub 条目。' : '连接 436 隧道后自动流式展示 Hacker News 高赞热帖与 GitHub 暴涨项目。', 'muted'));
  } else {
    for (const it of s2Items) {
      const card = el('div', '', 'feed-mini-card');
      const link = el('a', it.title);
      link.href = it.url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      const meta = el('div', '', 'feed-mini-meta');
      meta.append(
        el('span', it.source_name || 'HN / GitHub'),
        btn('复制拆解指令', () => copyText(buildExternalPromptPacket('hn_breaking', it), '已复制第 2 篇 HN/爆款拆解包'), 'btn-tiny'),
      );
      card.append(link, meta);
      s2.append(card);
    }
  }

  // Slot 3 summary box (highlight the 3 main WeChat tracks first)
  const s3 = $('slot3SummaryBox');
  s3.replaceChildren();
  const orderedCats = [...(vault.categories || [])].sort((a, b) => Number(Boolean(b.in_main_focus)) - Number(Boolean(a.in_main_focus)));
  for (const cat of orderedCats) {
    const row = el('div', '', 'slot3-stat-row');
    const prefix = cat.in_main_focus ? '🎯 主号轮转 · ' : '📦 扩展储备 · ';
    row.append(el('span', prefix + cat.label), el('strong', `${cat.count} 篇`));
    row.addEventListener('click', () => {
      state.vaultCategory = state.vaultCategory === cat.key ? 'focus_main' : cat.key;
      loadWechatStudio();
    });
    s3.append(row);
  }

  // Vault category chips
  const chips = $('vaultCategoryChips');
  chips.replaceChildren();
  const focusChip = btn(`🎯 主号三赛道严选 (${mainFocusTotal})`, () => { state.vaultCategory = 'focus_main'; loadWechatStudio(); }, `chip${state.vaultCategory === 'focus_main' ? ' active' : ''}`);
  const allChip = btn(`全部全景库 (${vault.total_all})`, () => { state.vaultCategory = ''; loadWechatStudio(); }, `chip${state.vaultCategory === '' ? ' active' : ''}`);
  chips.append(focusChip, allChip);
  for (const cat of orderedCats) {
    const c = btn(`${cat.in_main_focus ? '★ ' : ''}${cat.label} (${cat.count})`, () => {
      state.vaultCategory = cat.key;
      loadWechatStudio();
    }, `chip${state.vaultCategory === cat.key ? ' active' : ''}`);
    chips.append(c);
  }

  renderVaultList(vault.items || []);
}

function renderVaultList(items) {
  const list = $('vaultCardList');
  list.replaceChildren();
  if (!items.length) {
    list.append(el('p', '暂无匹配的经验条目，请调整分类或搜索词。', 'muted'));
    $('vaultDetailPane').replaceChildren(el('p', '未找到匹配条目。', 'empty-hint'));
    return;
  }
  if (!state.selectedVaultId || !items.some(x => x.id === state.selectedVaultId)) {
    state.selectedVaultId = items[0].id;
  }
  for (const item of items) {
    const card = el('article', '', `vault-card${item.id === state.selectedVaultId ? ' selected' : ''}`);
    const badges = el('div', '', 'badge-row');
    badges.append(
      el('span', item.category_label || item.category, 'badge green'),
      el('span', item.evidence?.source || 'tracemesh', 'badge'),
      el('span', item.evidence?.date || '', 'badge amber'),
    );
    card.append(
      badges,
      el('h3', item.title || item.id),
      el('p', item.hook || item.accomplishment || '', 'vault-card-hook'),
    );
    card.addEventListener('click', () => {
      state.selectedVaultId = item.id;
      renderVaultList(items);
    });
    list.append(card);
  }
  const chosen = items.find(x => x.id === state.selectedVaultId) || items[0];
  renderVaultDetail(chosen);
}

function renderVaultDetail(item) {
  const pane = $('vaultDetailPane');
  pane.replaceChildren();
  if (!item) return;

  const header = el('div', '', 'detail-header');
  const badges = el('div', '', 'badge-row');
  badges.append(
    el('span', item.category_label || item.category, 'badge green'),
    el('span', `来源引擎：${item.evidence?.source || 'unknown'}`, 'badge'),
    el('span', `日期：${item.evidence?.date || '未知'}`, 'badge amber'),
  );
  header.append(badges, el('h2', item.title), el('p', `💡 一句话钩子：${item.hook || ''}`, 'muted'));

  const actions = el('div', '', 'detail-actions');
  actions.append(
    btn('📋 一键复制 Gem 写稿指令包 (material.md)', () => copyText(item.gem_packet_md, '已复制完整 Gem 写稿指令包！可直接粘贴到「木乔公众号」Gem'), 'btn-primary'),
    btn('⬇ 下载 .md 素材包', () => downloadMd(`exp-${item.id}.md`, item.gem_packet_md), 'btn-secondary'),
    btn('🔎 在全源搜索中定位原对话', () => {
      const ev = item.evidence || {};
      const rawSid = String(ev.session_id || '').split(/[,/;\s]+/)[0].replace(/…|\.\.\./g, '').trim();
      setTab('search');
      $('omniQueryInput').value = rawSid.length >= 8 ? '' : (item.title.slice(0, 12));
      $('omniProjectInput').value = ev.project ? String(ev.project).split('/').filter(Boolean).pop() || '' : '';
      $('omniAccomplishedCheck').checked = false;
      runOmniSearch(false, rawSid);
    }, 'btn-accent'),
  );

  const bAccomp = el('section', '', 'detail-block');
  bAccomp.append(el('h4', '✅ 做成了什么事（具体成果、产物与指标）'), el('p', item.accomplishment || ''));

  const bProb = el('section', '', 'detail-block');
  bProb.append(el('h4', '🎯 真实背景与原始痛点'), el('p', item.problem || ''));

  const bProc = el('section', '', 'detail-block');
  bProc.append(el('h4', '🛠️ 用 AI 做成这件事的详细全过程（核心架构、工具配合与关键转折）'), el('p', item.process || ''));

  const bSop = el('section', '', 'detail-block');
  bSop.append(el('h4', '📐 可直接复用的工程经验 / SOP（读者拿走即用）'));
  const ul = el('ul');
  for (const step of (item.reusable_sop || [])) ul.append(el('li', step));
  bSop.append(ul);

  const bBound = el('section', '', 'detail-block');
  bBound.append(el('h4', '⚖️ 诚实边界与未验范围'), el('p', item.boundaries || ''));

  const ev = item.evidence || {};
  const bEv = el('section', '', 'detail-block');
  bEv.append(
    el('h4', '🔗 TraceMesh 原始会话证据链'),
    el('p', `来源：${ev.source || '-'}  |  会话 ID：${ev.session_id || '-'}  |  项目：${ev.project || '-'}\n消息/文件依据：${ev.message_refs || '-'}`),
  );

  pane.append(header, actions, bAccomp, bProb, bProc, bSop, bBound, bEv);
}

async function loadWechatStudio() {
  const params = new URLSearchParams();
  if (state.vaultCategory) params.set('category', state.vaultCategory);
  if (state.vaultQuery) params.set('q', state.vaultQuery);
  try {
    const data = await apiGet(`/api/reuse/wechat-studio?${params}`);
    renderWechatStudio(data);
  } catch (err) {
    toast(`经验库加载异常：${err.message}`);
  }
}

function renderStoresBar(data) {
  state.stores = data.stores || [];
  const activeStores = state.stores.filter(s => !s.is_archive);
  const activeSessions = activeStores.reduce((acc, s) => acc + (s.session_count || 0), 0);
  $('kpiStores').textContent = `${activeStores.length} 个活跃库`;
  $('kpiStoresSub').textContent = `另含 ${state.stores.length - activeStores.length} 个历史归档库 · 已穿透 AccountMesh 多槽位`;
  $('kpiSessions').textContent = `${activeSessions.toLocaleString()} 场`;

  const bar = $('storePillsBar');
  bar.replaceChildren();
  const sel = $('omniSourceSelect');
  const prevVal = sel.value;
  sel.replaceChildren(el('option', '全部来源与槽位'));
  sel.firstChild.value = '';

  for (const st of state.stores) {
    if (st.session_count <= 0) continue;
    const pill = el('button', '', 'store-pill');
    pill.type = 'button';
    pill.append(el('span', st.label), el('strong', String(st.session_count)));
    pill.addEventListener('click', () => {
      setTab('search');
      $('omniSourceSelect').value = st.store_key;
      if (st.is_archive) $('omniArchivesCheck').checked = true;
      runOmniSearch(false);
    });
    bar.append(pill);

    const opt = el('option', `${st.label} (${st.session_count})`);
    opt.value = st.store_key;
    sel.append(opt);
  }
  sel.value = prevVal;
}

function renderTopicChipBar(containerId, currentKey, onPick) {
  const row = $(containerId);
  row.replaceChildren();
  for (const t of TOPIC_DEFS) {
    const c = btn(t.label, () => onPick(t.key), `chip${currentKey === t.key ? ' active' : ''}`);
    row.append(c);
  }
}

async function runOmniSearch(append = false, highlightSidPrefix = '') {
  if (!append) state.searchOffset = 0;
  renderTopicChipBar('searchTopicChips', state.searchTopic, key => {
    state.searchTopic = key;
    runOmniSearch(false);
  });

  const params = new URLSearchParams({
    q: $('omniQueryInput').value.trim(),
    source: $('omniSourceSelect').value,
    project: $('omniProjectInput').value.trim(),
    topic: state.searchTopic,
    role: $('omniRoleSelect').value,
    sort: $('omniSortSelect').value,
    accomplished: $('omniAccomplishedCheck').checked ? '1' : '0',
    archives: $('omniArchivesCheck').checked ? '1' : '0',
    limit: '24',
    offset: String(state.searchOffset),
  });

  $('omniSearchMeta').textContent = '正在跨源检索…';
  try {
    const data = await apiGet(`/api/reuse/omni-search?${params}`);
    let items = data.items || [];
    if (highlightSidPrefix && items.length) {
      items = [...items].sort((a, b) => (b.id.startsWith(highlightSidPrefix) ? 1 : 0) - (a.id.startsWith(highlightSidPrefix) ? 1 : 0));
    }
    state.searchItems = append ? state.searchItems.concat(items) : items;
    state.searchOffset = data.next_offset || 0;
    $('omniMoreBtn').hidden = !data.has_more;
    $('omniSearchMeta').textContent = `匹配 ${data.total} 场对话 · 查询 ${data.stores_queried} 个库 · 耗时 ${data.elapsed_ms} ms`;
    renderSearchResults(state.searchItems);
  } catch (err) {
    $('omniSearchMeta').textContent = `检索失败：${err.message}`;
  }
}

function renderSearchResults(items) {
  const grid = $('omniSearchResults');
  grid.replaceChildren();
  if (!items.length) {
    grid.append(el('p', '没有找到匹配的会话。试试放宽筛选、取消“仅看实质成事会话”，或使用 | 进行或搜索。', 'muted'));
    return;
  }
  for (const item of items) {
    const card = el('article', '', 'session-card');
    const badges = el('div', '', 'badge-row');
    badges.append(
      el('span', item.source_label, 'badge'),
      el('span', `成事分 ${item.deliverable_score}`, 'badge green'),
      el('span', `${item.message_count} 条消息`, 'badge amber'),
      el('span', fmtDate(item.updated_at), 'muted'),
    );
    card.append(badges, el('h3', item.title || item.id));
    if (item.project) {
      card.append(el('div', `📁 ${item.project}`, 'muted'));
    }
    if (item.user_goal) {
      card.append(el('div', `👤 原始诉求：${item.user_goal}`, 'goal-box'));
    }
    for (const snip of (item.snippets || []).slice(0, 2)) {
      card.append(el('div', `[#${snip.message_index} ${snip.role}] ${snip.text}`, 'snippet-item'));
    }
    if ((item.files_touched || []).length) {
      const frow = el('div', '', 'files-row');
      for (const f of item.files_touched.slice(0, 5)) {
        frow.append(el('span', f.split('/').slice(-2).join('/'), 'file-chip'));
      }
      card.append(frow);
    }
    const actions = el('div', '', 'card-actions');
    actions.append(
      btn('📖 抽屉阅读完整对话', () => openDrawer(item.store_key, item.id), 'btn-primary'),
      btn('⚡ 提炼公众号素材草稿', () => openDrawer(item.store_key, item.id, true), 'btn-accent'),
    );
    if (item.can_open_history) {
      const rawLink = el('a', '在经典阅读器打开 ↗', 'ghost-link');
      const hp = new URLSearchParams({system: 'linux', source: item.source, session: item.id});
      if (item.project) hp.set('project', item.project);
      rawLink.href = `/history?${hp}`;
      rawLink.target = '_blank';
      actions.append(rawLink);
    }
    card.append(actions);
    grid.append(card);
  }
}

async function loadRadar() {
  renderTopicChipBar('radarTopicChips', state.radarTopic, key => {
    state.radarTopic = key;
    loadRadar();
  });
  $('radarStatus').textContent = '正在扫描全源成事版图…';
  try {
    const params = new URLSearchParams({limit: '30'});
    if (state.radarTopic) params.set('topic', state.radarTopic);
    const data = await apiGet(`/api/reuse/omni-radar?${params}`);
    state.radarData = data;
    const sum = data.summary || {};
    $('kpiAccomplished').textContent = `${sum.accomplished_sessions || 0} 场`;
    $('kpiProjectsSub').textContent = `覆盖活跃工程项目 ${sum.active_projects || 0} 个`;
    $('radarStatus').textContent = `共发现 ${sum.accomplished_sessions || 0} 场实质成事对话，聚合为 ${(data.project_clusters || []).length} 个高频工程簇。点击任一对话直接展开阅读或提炼公众号素材。`;

    const grid = $('radarClustersGrid');
    grid.replaceChildren();
    for (const cl of (data.project_clusters || [])) {
      const card = el('article', '', 'cluster-card');
      const badges = el('div', '', 'badge-row');
      badges.append(
        el('span', cl.topic_label || cl.topic, 'badge green'),
        el('span', `${cl.session_count} 场成事会话`, 'badge amber'),
      );
      card.append(
        badges,
        el('h3', cl.project_name || '未绑定项目'),
        el('p', `协作引擎：${(cl.sources || []).join(' · ')}`, 'muted'),
      );
      for (const hl of (cl.highlights || [])) {
        const hbox = el('div', '', 'cluster-highlight');
        hbox.append(
          el('strong', `[${hl.source_label}] ${hl.title}`),
          el('div', `${hl.message_count} 条消息 · 成事分 ${hl.deliverable_score} · ${fmtDate(hl.updated_at)}`, 'muted'),
        );
        hbox.addEventListener('click', () => openDrawer(hl.store_key, hl.id));
        card.append(hbox);
      }
      card.append(btn('🔍 查看该项目全部会话', () => {
        setTab('search');
        $('omniProjectInput').value = cl.project_name === '未绑定项目' ? '' : cl.project_name;
        $('omniQueryInput').value = '';
        runOmniSearch(false);
      }, 'btn-secondary'));
      grid.append(card);
    }
  } catch (err) {
    $('radarStatus').textContent = `成事雷达加载失败：${err.message}`;
  }
}

async function openDrawer(storeKey, sessionId, autoExtract = false) {
  state.drawer = {storeKey, sessionId, query: '', offset: 0, sessionMeta: null, messages: []};
  $('drawerFilterInput').value = '';
  $('drawerDraftBox').hidden = true;
  $('drawerBackdrop').hidden = false;
  $('sessionDrawer').hidden = false;
  await loadDrawerMessages(false);
  if (autoExtract) generateDraftFromDrawer();
}

function closeDrawer() {
  $('drawerBackdrop').hidden = true;
  $('sessionDrawer').hidden = true;
}

async function loadDrawerMessages(append = false) {
  const d = state.drawer;
  if (!append) d.offset = 0;
  $('drawerStatus').textContent = '正在读取公开对话记录…';
  try {
    const params = new URLSearchParams({
      store_key: d.storeKey,
      session: d.sessionId,
      offset: String(d.offset),
      limit: '80',
      q: d.query,
    });
    const data = await apiGet(`/api/reuse/omni-messages?${params}`);
    d.sessionMeta = data.session;
    d.messages = append ? d.messages.concat(data.items || []) : (data.items || []);
    d.offset = data.next_offset || 0;

    $('drawerBadges').replaceChildren(
      el('span', data.session.source_label || data.session.source, 'badge'),
      el('span', `会话 ID: ${data.session.id}`, 'badge amber'),
    );
    $('drawerTitle').textContent = data.session.title || data.session.id;
    $('drawerProject').textContent = data.session.project ? `项目路径：${data.session.project}` : '未绑定特定目录';

    const fbar = $('drawerFilesBar');
    fbar.replaceChildren();
    for (const f of (data.session.files_touched || [])) {
      fbar.append(el('span', f, 'file-chip'));
    }

    const box = $('drawerMessages');
    box.replaceChildren();
    for (const m of d.messages) {
      const row = el('div', '', `msg-bubble role-${m.role}`);
      const roleMap = {user: '👤 我的输入 (user)', assistant: '🤖 助手回复 (assistant)', tool: `🔧 工具记录 (${m.kind})`};
      const meta = el('div', '', 'msg-meta');
      meta.append(el('span', `#${m.message_index} · ${roleMap[m.role] || m.role}`), el('span', fmtDate(m.ts_ms)));
      row.append(meta, el('pre', m.text, 'msg-body'));
      box.append(row);
    }
    $('drawerMoreBtn').hidden = !data.has_more;
    $('drawerStatus').textContent = `已展示 ${d.messages.length} / ${data.total} 条公开脱敏消息（已自动排除内部 thinking）`;
  } catch (err) {
    $('drawerStatus').textContent = `读取会话失败：${err.message}`;
  }
}

function generateDraftFromDrawer() {
  const meta = state.drawer.sessionMeta || {};
  const msgs = state.drawer.messages || [];
  const userMsgs = msgs.filter(m => m.role === 'user' && m.text.trim().length > 8).slice(0, 3);
  const asstMsgs = msgs.filter(m => m.role === 'assistant' && m.text.trim().length > 20).slice(-2);
  const md = [
    `# 公众号个人实战经验草稿包（从 TraceMesh 会话直提）`,
    `- **会话标题**：${meta.title || ''}`,
    `- **来源与会话 ID**：\`${meta.source_label || meta.source}\` | \`${meta.id || ''}\``,
    `- **关联项目**：\`${meta.project || '未绑定'}\``,
    `- **涉及文件**：${(meta.files_touched || []).join(', ') || '见对话记录'}`,
    '',
    '## 一、 原始需求与现场痛点（我的原话摘录）',
    ...(userMsgs.length ? userMsgs.map(m => `> [#${m.message_index}] ${m.text.slice(0, 500).replace(/\n+/g, ' ')}`) : ['- （请补充当时的痛点）']),
    '',
    '## 二、 最终交付成果与关键结论（助手收尾摘录）',
    ...(asstMsgs.length ? asstMsgs.map(m => `[#${m.message_index}]\n${m.text.slice(0, 900)}`) : ['- （加载更多消息以捕获末尾交付总结）']),
    '',
    '## 三、 给「木乔公众号」Gem 的成稿要求',
    '- 按「卡点起手 ➔ 最短打通路径与架构细节 ➔ 可复用 SOP ➔ 诚实边界」成文，严禁 AI 腔套话，标题控制在 32 字以内。',
  ].join('\n');
  $('drawerDraftTextarea').value = md;
  $('drawerDraftBox').hidden = false;
}

// Wire events
for (const key of ['wechat', 'search', 'radar']) {
  const cap = key[0].toUpperCase() + key.slice(1);
  $(`tab${cap}`).addEventListener('click', () => setTab(key));
}
$('vaultSearchBtn').addEventListener('click', () => {
  state.vaultQuery = $('vaultSearchInput').value.trim();
  loadWechatStudio();
});
$('vaultSearchInput').addEventListener('keydown', e => {
  if (e.key === 'Enter') {
    e.preventDefault();
    state.vaultQuery = $('vaultSearchInput').value.trim();
    loadWechatStudio();
  }
});
$('omniSearchForm').addEventListener('submit', e => {
  e.preventDefault();
  runOmniSearch(false);
});
$('omniResetBtn').addEventListener('click', () => {
  $('omniQueryInput').value = '';
  $('omniSourceSelect').value = '';
  $('omniProjectInput').value = '';
  $('omniRoleSelect').value = '';
  $('omniSortSelect').value = 'value';
  $('omniAccomplishedCheck').checked = true;
  $('omniArchivesCheck').checked = false;
  state.searchTopic = '';
  runOmniSearch(false);
});
$('omniMoreBtn').addEventListener('click', () => runOmniSearch(true));
$('drawerCloseBtn').addEventListener('click', closeDrawer);
$('drawerBackdrop').addEventListener('click', closeDrawer);
$('drawerFilterBtn').addEventListener('click', () => {
  state.drawer.query = $('drawerFilterInput').value.trim();
  loadDrawerMessages(false);
});
$('drawerFilterInput').addEventListener('keydown', e => {
  if (e.key === 'Enter') {
    e.preventDefault();
    state.drawer.query = $('drawerFilterInput').value.trim();
    loadDrawerMessages(false);
  }
});
$('drawerExtractBtn').addEventListener('click', generateDraftFromDrawer);
$('drawerCopyDraftBtn').addEventListener('click', () => copyText($('drawerDraftTextarea').value, '已复制会话经验草稿包'));
$('drawerHideDraftBtn').addEventListener('click', () => { $('drawerDraftBox').hidden = true; });
$('drawerMoreBtn').addEventListener('click', () => loadDrawerMessages(true));

async function bootStudio() {
  const urlParams = new URLSearchParams(window.location.search);
  const urlTab = urlParams.get('tab');
  if (urlTab) setTab(urlTab, false);
  if (urlParams.get('store_key') && urlParams.get('session')) {
    openDrawer(urlParams.get('store_key'), urlParams.get('session'));
  }
  const [storesRes] = await Promise.allSettled([
    apiGet('/api/reuse/omni-stores'),
    loadWechatStudio(),
    loadRadar(),
  ]);
  if (storesRes.status === 'fulfilled') renderStoresBar(storesRes.value);
}

bootStudio();
