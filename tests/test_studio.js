'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

class NodeStub {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.listeners = {};
    this.textContent = '';
    this.value = '';
    this.className = '';
    this.hidden = false;
    this.checked = false;
    this.attributes = {};
    this.dataset = {};
  }
  get firstChild() { return this.children[0] || null; }
  append(...nodes) { for (const n of nodes) { n.parent = this; this.children.push(n); } }
  replaceChildren(...nodes) { this.children = []; this.textContent = ''; this.append(...nodes); }
  addEventListener(name, fn) { this.listeners[name] = fn; }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return this.attributes[k]; }
  click() { return this.listeners.click?.({preventDefault() {}}); }
  remove() {}
}

const html = fs.readFileSync(path.join(__dirname, '../static/studio.html'), 'utf8');
const elements = Object.fromEntries(
  [...html.matchAll(/<(\w+)[^>]*\bid="([^"]+)"[^>]*>/g)].map(m => [
    m[2],
    Object.assign(new NodeStub(m[1]), {
      hidden: /\bhidden\b/.test(m[0]),
      checked: /\bchecked\b/.test(m[0]),
    }),
  ])
);
const body = new NodeStub('body');
const document = {
  body,
  getElementById: id => elements[id],
  createElement: tag => new NodeStub(tag),
};
const flatten = n => (n.textContent || '') + '\n' + (n.children || []).map(flatten).join('\n');

const clipboard = [];
const fetchLog = [];
const sampleVaultItem = {
  id: 'exp-test-1',
  category: 'ai_agent',
  category_label: 'AI Agent 与工具链基建',
  title: '4.4GB 会话库 2 秒预算优化实战',
  hook: '窄索引与延迟物化将查询压至 0.02s',
  accomplishment: '实现窄索引与布尔短路排名',
  problem: 'LIMIT 10 依然超时',
  process: '分析溢出页并推迟大字段读取',
  reusable_sop: ['先看 EXPLAIN QUERY PLAN', '纯中文跳过 lower()'],
  boundaries: '仅针对本地 SQLite 派生缓存测量',
  gem_packet_md: '# 素材包\n<script>literal</script>',
  evidence: {source: 'codex', session_id: '01a1test', date: '2026-11-07', project: '/TraceMesh', message_refs: '#12'},
};

const mockFetch = async url => {
  fetchLog.push(url);
  const parsed = new URL(url, 'http://local');
  if (parsed.pathname === '/api/reuse/omni-stores') {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        stores: [
          {store_key: 'antigravity-darring-1', source: 'antigravity', slot: 'darring', is_archive: false, label: 'Antigravity [darring]', session_count: 309},
          {store_key: 'codex-1', source: 'codex', slot: '', is_archive: false, label: 'Codex', session_count: 42},
        ],
      }),
    };
  }
  if (parsed.pathname === '/api/reuse/wechat-studio') {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        live_436: {
          status: 'online',
          collected_at: '2026-11-18T01:00:00Z',
          slot1_big_tech: [{title: 'Claude Code 2.1 Released', source_name: 'Anthropic', url: 'https://anthropic.com/news'}],
          slot2_hn_breaking: [{title: 'Show HN: Local SQLite Agent Trace', source_name: 'Hacker News (412 pts)', url: 'https://news.ycombinator.com/item?id=1'}],
        },
        experience_vault: {
          total_all: 2,
          total_main_focus: 1,
          total_filtered: 1,
          categories: [{key: 'ai_agent', label: 'AI Agent 与工具链基建', count: 1, in_main_focus: true}],
          items: [sampleVaultItem],
        },
      }),
    };
  }
  if (parsed.pathname === '/api/reuse/omni-radar') {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        summary: {accomplished_sessions: 128, active_projects: 24},
        project_clusters: [{
          project: '/home/muqiao/桌面/TraceMesh',
          project_name: 'TraceMesh',
          topic: 'ai_agent',
          topic_label: 'AI Agent 与工具链基建',
          session_count: 8,
          sources: ['Codex', 'Antigravity [darring]'],
          highlights: [{store_key: 'codex-1', source: 'codex', source_label: 'Codex', id: 's1', title: 'Build Studio', deliverable_score: 98, message_count: 30, updated_at: Date.now()}],
        }],
      }),
    };
  }
  if (parsed.pathname === '/api/reuse/omni-search') {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        total: 1,
        stores_queried: 2,
        elapsed_ms: 19,
        has_more: false,
        items: [{
          store_key: 'antigravity-darring-1',
          source: 'antigravity',
          source_label: 'Antigravity [darring]',
          id: 'agy-sess-1',
          title: '重构公众号每日三篇流水线',
          project: '/home/muqiao/projects/wechat',
          deliverable_score: 96.5,
          message_count: 42,
          updated_at: Date.now(),
          user_goal: '把公众号改成每天三篇',
          snippets: [{message_index: 2, role: 'assistant', text: '已完成三栏设计'}],
          files_touched: ['history_core/omni.py'],
          can_open_history: false,
        }],
      }),
    };
  }
  if (parsed.pathname === '/api/reuse/omni-messages') {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        session: {id: 'agy-sess-1', source: 'antigravity', source_label: 'Antigravity [darring]', title: '重构公众号每日三篇流水线', project: '/wechat', files_touched: ['omni.py']},
        total: 2,
        has_more: false,
        items: [
          {message_index: 0, role: 'user', kind: 'message', ts_ms: Date.now(), text: '帮我检索所有对话找个人经验'},
          {message_index: 1, role: 'assistant', kind: 'message', ts_ms: Date.now(), text: '已检索全部 1,479 场对话并整理为详案'},
        ],
      }),
    };
  }
  throw new Error('Unexpected URL: ' + url);
};

let studioJs = fs.readFileSync(path.join(__dirname, '../static/studio.js'), 'utf8');
const context = {
  document,
  window: {location: {href: 'http://local/studio', pathname: '/studio', search: ''}, history: {replaceState() {}}},
  fetch: mockFetch,
  navigator: {clipboard: {writeText: async v => clipboard.push(v)}},
  URL,
  URLSearchParams,
  Blob,
  setTimeout: fn => { fn(); return 1; },
  clearTimeout: () => {},
  Date,
};
vm.createContext(context);
vm.runInContext(studioJs, context);

(async () => {
  await new Promise(r => setImmediate(r));
  await new Promise(r => setImmediate(r));

  assert.equal(elements.kpiStores.textContent, '2 个活跃库');
  assert.equal(elements.kpiSessions.textContent, '351 场');
  assert.equal(elements.kpiVaultCount.textContent, '1 / 2 篇');
  assert.ok(fetchLog.some(u => u.includes('category=focus_main')));
  assert.match(flatten(elements.slot1List), /Claude Code 2.1 Released/);
  assert.match(flatten(elements.slot2List), /Show HN: Local SQLite Agent Trace/);
  assert.match(flatten(elements.vaultDetailPane), /4.4GB 会话库 2 秒预算优化实战/);

  // Copy Gem packet from Vault detail
  const copyBtn = elements.vaultDetailPane.children[1].children[0];
  await copyBtn.click();
  assert.equal(clipboard.at(-1), '# 素材包\n<script>literal</script>');

  // Switch to Omni Search tab and open inline session drawer
  elements.tabSearch.click();
  await new Promise(r => setImmediate(r));
  assert.equal(elements.panelSearch.hidden, false);
  assert.match(flatten(elements.omniSearchResults), /重构公众号每日三篇流水线/);

  const firstCard = elements.omniSearchResults.children[0];
  const openDrawerBtn = firstCard.children.at(-1).children[0];
  await openDrawerBtn.click();
  assert.equal(elements.sessionDrawer.hidden, false);
  assert.match(flatten(elements.drawerMessages), /已检索全部 1,479 场对话/);

  // Extract draft inside drawer
  elements.drawerExtractBtn.click();
  assert.equal(elements.drawerDraftBox.hidden, false);
  assert.match(elements.drawerDraftTextarea.value, /重构公众号每日三篇流水线/);

  console.log('studio: 3-slot WeChat studio, AccountMesh slot pills, omni search, radar, and inline drawer passed');
})().catch(err => {
  console.error(err);
  process.exitCode = 1;
});
