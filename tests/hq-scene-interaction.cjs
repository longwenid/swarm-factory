const { output, pageURL, launchOptions } = require('./browser-support.cjs');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

async function exercise() {
  const browser = await chromium.launch(launchOptions);
  try {
    const page = await browser.newPage({viewport: {width: 1280, height: 820}, hasTouch: true, colorScheme: 'dark'});
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const root = {id: 'r', name: '主控', isRoot: true, role: 'coordinator', status: 'working'};
    const worker = {id: 'w', name: '👩🏽‍💻资源验证研发部', stageId: 'build', role: 'worker', status: 'working'};
    const state = {runId: 'scene-fixture', members: [root, worker], stages: [{id: 'build', title: '实现'}], posts: [], edges: [],
      totals: {inputTokens: 800, cachedInputTokens: 400, outputTokens: 200, totalTokens: 1000}};
    function post(id, from, to, kind) {
      return {id, from, to, kind, at: new Date().toISOString(), ...(kind === 'submission' ? {submissionPath: '/fixture/submission.md'} : {})};
    }
    state.posts.push(post('history', 'r', ['w'], 'assignment'));
    const old = post('old', 'human', ['retired'], 'submission');
    old.at = new Date(Date.now() - 600000).toISOString();
    state.posts.push(old);
    await page.addInitScript(() => {
      window.EventSource = class {
        constructor() { queueMicrotask(() => this.onopen?.()); }
        addEventListener() {}
      };
      window.memberSelections = [];
      window.addEventListener('swarm-select-member', event => window.memberSelections.push(event.detail.id));
    });
    const conversationRequests = [];
    let holdNext;
    await page.route('**/api/conversation?*', route => {
      const id = new URL(route.request().url()).searchParams.get('member');
      conversationRequests.push(id);
      if (holdNext) { holdNext(route); holdNext = null; return; }
      return route.fulfill({json:{member:id, messages:[{id:'msg-' + id, from:id, text:'conversation-' + id}], next:null}});
    });
    await page.route('**/api/state', route => route.fulfill({json: state}));
    await page.goto(pageURL('audit=1&exclude=w'));
    const stage = page.locator('#officeStage');
    const snapshot = () => stage.evaluate(el => JSON.parse(el.dataset.liveAudit));
    const push = () => page.evaluate(value => applyState(value), state);
    await page.waitForFunction(() => JSON.parse(document.querySelector('#officeStage').dataset.liveAudit || '{}').camera);
    const day = page.getByRole('button', {name: '白天', exact: true});
    const night = page.getByRole('button', {name: '夜间', exact: true});
    assert.equal(await night.getAttribute('aria-pressed'), 'true');
    await page.emulateMedia({colorScheme: 'light'});
    await page.waitForFunction(() => document.documentElement.dataset.theme === 'light');
    await page.locator('#officePause').click();
    const canvas = stage.locator('canvas');
    const daylight = await canvas.screenshot();
    await night.click();
    assert.notDeepEqual(await canvas.screenshot(), daylight);
    assert.equal(await page.locator('#officePause').getAttribute('aria-pressed'), 'true');
    await page.reload();
    await page.waitForFunction(() => Number(document.querySelector('#officeStage').dataset.renderCount) > 0);
    assert.equal(await night.getAttribute('aria-pressed'), 'true');
    await day.click();
    async function checkUsagePlacement() {
      const metric = await page.locator('.token-metric').boundingBox();
      const tabs = await page.getByRole('tablist').boundingBox();
      const office = await page.locator('.office-frame').boundingBox();
      assert.ok(metric.y >= 0 && metric.y + metric.height <= tabs.y);
      assert.ok(office.y + office.height <= page.viewportSize().height + 1);
    }
    await checkUsagePlacement();
    assert.equal(await page.locator('#metricTokens').textContent(), '1,000');
    await page.locator('#tokenSwitch').click();
    assert.equal(await page.locator('#metricTokens').textContent(), '50.0%');
    const bubble = page.locator('.office-person-label[data-member-id="w"]');
    const rootBubble = page.locator('.office-person-label[data-member-id="r"]');
    const drawer = page.locator('#memberDrawer');
    const select = id => page.evaluate(member => window.dispatchEvent(new CustomEvent('swarm-select-member', {detail:{id:member}})), id);
    const rootRow = page.locator('#sideMembers .member-button').filter({hasText:'主会话'});
    const workerRow = page.locator('#sideMembers').getByRole('button', {name:new RegExp('资源验证')});
    assert.equal(await bubble.locator('strong').textContent(), '👩🏽‍💻资源验证研');
    assert.equal(await bubble.getAttribute('data-full-name'), worker.name);
    assert.equal(await bubble.evaluate(el => getComputedStyle(el, '::before').content), 'none');
    assert.equal(await rootRow.evaluate(el => el.tabIndex), -1);
    assert.equal(await rootBubble.evaluate(el => el.tabIndex), -1);
    assert.equal(await rootBubble.getAttribute('role'), 'img');
    assert.doesNotMatch(await rootBubble.getAttribute('aria-label'), /点击|打开|查看/);
    assert.equal(await stage.getByRole('button', {name:/主会话/}).count(), 0);
    await rootRow.click();
    await rootBubble.click();
    const controlRoom = page.locator('#officeRooms button').first();
    await controlRoom.focus(); await page.keyboard.press('Enter');
    assert.equal(await controlRoom.getAttribute('aria-pressed'), 'true');
    await select('r');  // A stale selection event also obeys the current member identity.
    assert.equal(await drawer.isVisible(), false);
    assert.deepEqual(conversationRequests, []);
    await workerRow.focus(); await page.keyboard.press('Space');
    await drawer.getByText('conversation-w').waitFor();
    await select('r');
    assert.equal(await drawer.locator('#officeDetail h3').textContent(), worker.name);
    await page.keyboard.press('Escape');
    await workerRow.click(); await drawer.getByText('conversation-w').waitFor();
    await page.locator('#drawerClose').click();
    // The same list provides filters outside the office, including for the root.
    await page.locator('[data-tab="board"]').click();
    await rootRow.click();
    assert.equal(await page.locator('#memberFilter').inputValue(), 'r');
    await page.locator('[data-tab="office"]').click();
    assert.equal(await rootRow.evaluate(el => el.tabIndex), -1);
    await page.locator('#officeReset').click();
    await page.waitForFunction(() => JSON.parse(document.querySelector('#officeStage').dataset.liveAudit).camera.overview);
    await page.evaluate(() => { window.memberSelections.length = 0; });
    const bounds = await stage.boundingBox();
    let data = await snapshot();
    assert.ok(data.camera.corners.flat().every(axis => Math.abs(axis) <= 1));
    assert.equal(data.deskHandoffCount, 0);
    const x = bounds.x + bounds.width * .6, y = bounds.y + bounds.height * .75;
    await page.mouse.move(x, y); await page.mouse.down();
    await page.mouse.move(x + 75, y - 47, {steps: 5}); await page.mouse.move(x, y, {steps: 5}); await page.mouse.up();
    assert.deepEqual(await page.evaluate(() => window.memberSelections), []);
    await page.mouse.move(x, y); await page.mouse.down();
    await page.mouse.move(x - 76, y + 40, {steps: 5}); await page.mouse.up();
    const releasedAt = await page.evaluate(() => Date.now());
    await page.waitForFunction(at => {
      const frame = JSON.parse(document.querySelector('#officeStage').dataset.liveAudit);
      return !frame.camera.overview && Date.parse(frame.updatedAt) >= at;
    }, releasedAt);
    const pan = (await snapshot()).camera.target;
    assert.notDeepEqual(data.camera.target, pan);
    state.stages.push({id: 'review', title: '复核'}); await push();
    await page.waitForFunction(() => JSON.parse(document.querySelector('#officeStage').dataset.liveAudit).rooms === 3);
    const updatedTarget = (await snapshot()).camera.target;
    assert.ok(Math.hypot(...updatedTarget.map((axis, i) => axis - pan[i])) < 1e-9, 'a stage update must preserve the panned camera');
    await page.locator('#officeReset').click();
    await page.setViewportSize({width: 390, height: 844});
    await checkUsagePlacement();
    const rosterToggle = page.locator('#rosterToggle');
    await rosterToggle.click();
    await workerRow.click();
    await drawer.getByText('conversation-w').waitFor();
    await page.keyboard.press('Escape');
    assert.equal(await rosterToggle.getAttribute('aria-expanded'), 'true');
    await rosterToggle.focus(); await page.keyboard.press('Escape');
    assert.equal(await workerRow.isVisible(), false);
    await stage.scrollIntoViewIfNeeded();
    await page.waitForFunction(() => {
      const cam = JSON.parse(document.querySelector('#officeStage').dataset.liveAudit).camera;
      return cam.overview && cam.viewport[0] <= 390 && cam.corners.flat().every(v => Math.abs(v) <= 1);
    });
    const touch = await page.context().newCDPSession(page);
    const box = await stage.boundingBox(), sx = Math.round(box.x + box.width * .62), sy = Math.round(box.y + box.height * .6);
    await touch.send('Input.dispatchTouchEvent', {type:'touchStart', touchPoints:[{x:sx,y:sy}]});
    await touch.send('Input.dispatchTouchEvent', {type:'touchMove', touchPoints:[{x:sx+55,y:sy-40}]});
    await touch.send('Input.dispatchTouchEvent', {type:'touchEnd', touchPoints:[]});
    await page.waitForFunction(() => !JSON.parse(document.querySelector('#officeStage').dataset.liveAudit).camera.overview);
    await page.locator('#officeReset').click();
    await page.waitForFunction(() => JSON.parse(document.querySelector('#officeStage').dataset.liveAudit).camera.overview);
    data = await snapshot();
    const clickHead = async ([x, y]) => {
      const bounds = await stage.boundingBox();
      const point = [bounds.x + x, bounds.y + y];
      assert.equal(await page.evaluate(([x,y]) => document.elementFromPoint(x,y)?.tagName, point), 'CANVAS');
      await page.mouse.click(...point);
    };
    await clickHead(data.root.screen);
    assert.deepEqual(await page.evaluate(() => window.memberSelections), []);
    assert.equal(await drawer.isVisible(), false);
    await clickHead(data.participants.w.screen);
    await drawer.getByText('conversation-w').waitFor();
    assert.deepEqual(await page.evaluate(() => window.memberSelections), ['w']);
    await page.locator('#drawerClose').click();
    await bubble.click();
    assert.equal((await page.evaluate(() => window.memberSelections)).at(-1), 'w');
    await page.locator('#drawerClose').click();
    await stage.locator('canvas').focus(); await page.keyboard.press('Tab');
    assert.equal(await bubble.evaluate(el => el === document.activeElement), true);
    await page.keyboard.press('Enter');
    await drawer.getByText('conversation-w').waitFor();
    await page.locator('#drawerClose').click();
    // A native assignment may arrive before the recipient's first member snapshot.
    state.posts.push(post('native', 'r', ['later'], 'assignment'));
    await push();
    state.members.push({id:'later', name:'复核', stageId:'review', role:'worker', status:'waiting'});
    state.posts.push(post('shared', 'w', ['r'], 'submission'));
    state.posts.push(post('untargeted', 'w', [], 'message'));
    state.posts.push(post('human', 'human', ['r'], 'submission'));
    root.status = 'waiting'; await push(); await push();
    await page.waitForFunction(() => {
      const a = JSON.parse(document.querySelector('#officeStage').dataset.liveAudit);
      return a.completedDeliveries === 2 && a.root.isWatchingTV;
    }, null, {timeout: 120000});
    data = await snapshot();
    assert.equal(data.rootHandoffCount, 1);
    assert.equal(data.lastRootHandoff, 'native');
    assert.equal(data.deskHandoffCount, 2);
    assert.equal(data.root.status, 'waiting');
    const decisionAt = new Date().toISOString();
    old.delivery = {
      retired: {status:'replaced', resolution:{owner:'r', replacement:'w'}},
      w: {status:'queued', assignment:{fromTarget:'retired', at:decisionAt}}
    };
    await push(); await push();
    await page.waitForFunction(() => {
      const a = JSON.parse(document.querySelector('#officeStage').dataset.liveAudit);
      return a.completedDeliveries === 3 && a.root.isWatchingTV && a.lastRootHandoff === 'old';
    }, null, {timeout:120000});
    data = await snapshot();
    assert.equal(data.rootHandoffCount, 2);
    assert.equal(data.deskHandoffCount, 3);
    await select('w'); await drawer.getByText('conversation-w').waitFor();
    await select('later'); await drawer.getByText('conversation-later').waitFor();
    await select('r');
    assert.equal(await drawer.locator('#officeDetail h3').textContent(), '复核');
    // An open member can acquire the root identity on the next state snapshot.
    const promoted = state.members.find(m => m.id === 'later');
    const delayedFetch = new Promise(resolve => { holdNext = resolve; });
    promoted.conversationRevision = 'pre-promotion';
    await push();
    const stale = await delayedFetch;
    const requestsBeforePromotion = conversationRequests.length;
    root.isRoot = false;
    promoted.isRoot = true;
    promoted.conversationRevision = 'updated';
    await push();
    assert.equal(await drawer.isVisible(), false);
    await select('later');
    assert.equal(await drawer.isVisible(), false);
    assert.equal(conversationRequests.length, requestsBeforePromotion);
    assert.equal(await page.locator('.office-person-label[data-member-id="later"]').evaluate(el => el.tabIndex), -1);
    await select('w'); await drawer.getByText('conversation-w').waitFor();
    await stale.fulfill({json:{member:'later', messages:[{id:'obsolete', text:'stale response'}]}});
    await page.evaluate(() => new Promise(requestAnimationFrame));
    assert.equal(await drawer.locator('#memberMessages article p').textContent(), 'conversation-w');
    assert.ok(!conversationRequests.includes('r'));
    assert.deepEqual(errors, []);
    fs.writeFileSync(path.join(output,'scene-interaction.json'), JSON.stringify({
      checks:['system theme followed until manual override', 'theme repaints paused scene and persists on reload',
        'token total and cache share above tabs on desktop and mobile', 'desktop and portrait overview fits bounds',
        'mouse and touch pan', 'returning drag does not select', 'refresh preserves manual view',
        'root actor, label, list and stale selection leave conversations closed', 'root skipped by keyboard; child actor, label, list and keyboard open details',
        'member switching and promotion close stale conversations', 'non-office root filter works', 'short grapheme labels without status dot','native and shared directed handoffs run once',
        'retired recipient redirect animates only the fresh target','waiting root returns to TV'],
      conversationRequests, rootHandoffs:data.rootHandoffCount, handoffs:data.deskHandoffCount, watchingTV:data.root.isWatchingTV
    }, null, 2));
  } finally {
    await browser.close();
  }
}
exercise().then(() => console.log('Scene interaction checks passed')).catch(error => { console.error(error); process.exitCode = 1; });
