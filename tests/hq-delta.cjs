const {output: testOutput, pageURL, launchOptions} = require('./browser-support.cjs');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
fs.mkdirSync(testOutput, {recursive: true});
const member = (id, status, extra = {}) => ({id, name: id, nickname: id, path: '/root/' + id, role: id === 'root' ? 'coordinator' : 'worker', status,
  isRoot: id === 'root', brief: 'delta test', currentTask: 'delta test', inputTokens: 0, outputTokens: 0, turns: 0, employment: 'employed', ...extra});
const fixture = revision => ({revision, members: [member('root', 'waiting'), member('alice', 'working', {name: 'api-author', nickname: 'Ada', stageId: 'build', stageTitle: 'Build'})],
  stages: [{id: 'build', title: 'Build', memberIds: ['alice']}], posts: [{id: 'p1', at: '2026-01-01T00:00:00Z', from: 'alice', to: [], kind: 'message', text: 'hello'}],
  edges: [], totals: {}, sharedBoard: {enabled: true}, updatedAt: new Date().toISOString()});
(async () => {
  const browser = await chromium.launch(launchOptions);
  const page = await browser.newPage({viewport: {width: 1280, height: 900}});
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  let fetches = 0, served = fixture(1);
  await page.addInitScript(() => {
    window.__listeners = {};
    window.EventSource = class {
      constructor() { queueMicrotask(() => this.onopen?.()); }
      addEventListener(name, fn) { (window.__listeners[name] ||= []).push(fn); }
    };
    window.__emit = (name, data) => (window.__listeners[name] || []).forEach(fn => fn({data: JSON.stringify(data)}));
  });
  await page.route('**/api/state', route => { fetches++; route.fulfill({json: served}); });
  const conversationCalls = [];
  await page.route('**/api/conversation?*', route => {
    const params = new URL(route.request().url()).searchParams;
    const older = params.get('before');
    conversationCalls.push(params.get('member'));
    const message = (id,at,text) => ({id,at,text,from:'alice',to:[],kind:'message'});
    route.fulfill({json:{member:'alice', messages:older ? [message('older','2025-12-31T00:00:00Z','旧消息')] : [
      message('a','2026-01-01T00:00:00.000920Z','本轮真实的成员正文'),
      message('z','2026-01-01T00:00:00.000011Z','毫秒内的上一条消息')], next:older ? null : 'z'}});
  });
  await page.goto(pageURL('audit=0'));
  await page.waitForFunction(() => window.swarmBoardState && window.swarmBoardState.revision === 1);
  assert.equal(fetches, 1);
  const workingName = page.locator('.office-person-label[data-full-name="api-author"][data-busy="true"] strong');
  await workingName.waitFor({state: 'attached'});
  assert.equal(await workingName.textContent(), 'api-au');
  await page.locator('#sharedTarget').evaluate(select => { select.value = 'alice'; });

  // A delta updates alice's status and role label without replacing her identity or refetching.
  await page.evaluate(() => window.__emit('delta', {base: 1, revision: 2, set: {updatedAt: new Date().toISOString()}, unset: [],
    members: {upsert: [{id: 'alice', name: 'api-author', nickname: 'Ada', roleLabel: '接口实现', path: '/root/alice', role: 'worker', status: 'completed', isRoot: false, brief: 'delta test',
      currentTask: 'done', inputTokens: 0, outputTokens: 0, turns: 0, employment: 'employed', stageId: 'build', stageTitle: 'Build'}], order: ['root', 'alice']},
    posts: {drop: 0, add: [{id: 'p2', at: '2026-01-01T00:00:01Z', from: 'alice', to: [], kind: 'result', text: 'finished'}]}}));
  await page.waitForFunction(() => window.swarmBoardState.revision === 2);
  const after = await page.evaluate(() => ({status: window.swarmBoardState.members.find(m => m.id === 'alice').status, posts: window.swarmBoardState.posts.map(p => p.id), members: window.swarmBoardState.members.length}));
  assert.deepEqual(after, {status: 'completed', posts: ['p1', 'p2'], members: 2});
  assert.equal(fetches, 1, 'a matching delta must not trigger a refetch');
  await page.locator('.office-person-label[data-full-name="接口实现"]').waitFor({state: 'attached'});
  assert.equal(await page.locator('#sideMembers strong').last().textContent(), '接口实现');
  assert.equal(await page.locator('#memberFilter option[value="alice"]').textContent(), '接口实现');
  assert.equal(await page.locator('#sharedTarget option[value="alice"]').textContent(), '@接口实现');
  assert.equal(await page.locator('#sharedTarget').inputValue(), 'alice');
  const latestActivity = page.locator('#activityList button').first();
  assert.match(await latestActivity.textContent(), /接口实现 · finished/);
  await latestActivity.click();
  assert.equal(await page.locator('#dialogBody').textContent(), 'finished');
  await page.locator('#dialogClose').click();
  await page.evaluate(() => window.dispatchEvent(new CustomEvent('swarm-select-member', {detail: {id: 'alice'}})));
  assert.equal(await page.locator('#officeDetail h3').textContent(), '接口实现');
  assert.equal(await page.locator('#memberDrawer').isVisible(), true);
  await page.getByText('本轮真实的成员正文').waitFor();
  assert.deepEqual(conversationCalls, ['alice']);
  await page.getByRole('button', {name:'加载更早的消息'}).click();
  await page.getByText('旧消息',{exact:true}).waitFor();
  assert.deepEqual(await page.locator('#memberMessages article p').allTextContents(),
    ['本轮真实的成员正文','毫秒内的上一条消息','旧消息']);
  await page.keyboard.press('Escape');
  assert.equal(await page.locator('#memberDrawer').isVisible(), false);
  await page.locator('[data-tab="board"]').click();
  assert.deepEqual(await page.locator('.post-name').allTextContents(), ['接口实现', '接口实现']);
  await page.locator('[data-tab="members"]').click();
  await page.locator('#search').fill('接口实现');
  assert.deepEqual(await page.locator('.member-card h3').allTextContents(), ['接口实现']);

  // A delta that does not start at the current revision must trigger a full resync.
  served = fixture(9);
  await page.evaluate(() => window.__emit('delta', {base: 5, revision: 6, set: {}, unset: [], members: {upsert: [], order: ['root']}, posts: {drop: 0, add: []}}));
  await page.waitForFunction(() => window.swarmBoardState.revision === 9);
  assert.equal(fetches, 2, 'a gap must refetch the full state');
  assert.equal(await page.evaluate(() => window.swarmBoardState.members.length), 2);

  // A full state event still replaces everything and resets the base for the next delta.
  await page.evaluate(() => window.__emit('state', {...JSON.parse(JSON.stringify(window.swarmBoardState)), revision: 20}));
  await page.waitForFunction(() => window.swarmBoardState.revision === 20);
  await page.evaluate(() => window.__emit('delta', {base: 20, revision: 21, set: {}, unset: [], members: {upsert: [], order: ['root', 'alice']}, posts: {full: []}}));
  await page.waitForFunction(() => window.swarmBoardState.revision === 21);
  assert.equal(await page.evaluate(() => window.swarmBoardState.posts.length), 0);
  assert.equal(fetches, 2);
  const sameRole = fixture(22);
  sameRole.members[1].roleLabel = '接口实现';
  sameRole.members.push(member('bob', 'working', {roleLabel: '接口实现'}));
  await page.evaluate(data => window.__emit('state', data), sameRole);
  assert.equal(await page.locator('#sharedTarget option[value="alice"]').textContent(), '@接口实现（/root/alice）');
  assert.equal(await page.locator('#sharedTarget option[value="bob"]').textContent(), '@接口实现（/root/bob）');
  await page.locator('[data-tab="board"]').click();
  const attempts = [];
  await page.route('**/api/board/messages', async route => {
    attempts.push(route.request().postDataJSON());
    if (attempts.length < 3) return route.abort();
    await route.fulfill({json:{event:{to:['bob']}}});
  });
  await page.locator('#sharedText').fill('交接');
  await page.locator('#sharedTarget').selectOption('alice');
  for (let i=0;i<2;i++) {
    await page.locator('#sharedSubmit').click();
    await page.waitForFunction(() => !document.querySelector('#sharedSubmit').disabled);
  }
  await page.locator('#sharedTarget').selectOption('bob');
  await page.locator('#sharedSubmit').click();
  await page.waitForFunction(() => !document.querySelector('#sharedText').value);
  assert.equal(attempts[0].clientId,attempts[1].clientId);
  assert.notEqual(attempts[1].clientId,attempts[2].clientId);
  assert.deepEqual(attempts.map(a=>a.mentions),[['alice'],['alice'],['bob']]);
  assert.deepEqual(errors, []);
  await browser.close();
  console.log('Delta push browser checks passed');
})().catch(error => { console.error(error); process.exit(1); });
