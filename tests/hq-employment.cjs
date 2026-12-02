const {output: testOutput, pageURL, launchOptions}=require('./browser-support.cjs');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const output = testOutput;
const worker = (id,status='waiting') => ({id,name:id,path:'/root/'+id,stageId:'build',stageTitle:'功能实现',role:'worker',status,employment:'employed',brief:'隔离浏览器测试成员'});
let state={runId:'employment-fixture',updatedAt:new Date().toISOString(),stages:[{id:'build',title:'功能实现'}],members:[{...worker('root'),isRoot:true,role:'coordinator'},worker('keeper','completed')],posts:[],edges:[],sharedBoard:{enabled:true,bridge:{status:'offline'}}};
(async()=>{
 const browser=await chromium.launch(launchOptions);
 try {
 const page=await browser.newPage({viewport:{width:1365,height:1050}});const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.addInitScript(()=>{window.EventSource=class{addEventListener(){}};});
 await page.route('**/api/state',route=>route.fulfill({json:state}));
 await page.goto(pageURL('audit=1&exclude=keeper,new,other'));
 await page.waitForFunction(()=>document.querySelector('#officeStage').dataset.stageCount==='1');
 assert.equal(await page.locator('#officeStage').getAttribute('data-recruitment-count'),'0');
 const push=()=>page.evaluate(data=>applyState(data),state);
 const audit=()=>page.locator('#officeStage').evaluate(el=>JSON.parse(el.dataset.liveAudit));
 state.members.push(worker('new'));
 await page.evaluate(data => {
   // Capture the moving recruit in the browser as soon as an audited frame is available.
   const stage = document.querySelector('#officeStage');
   const sample = new MutationObserver(() => {
     const recruit = JSON.parse(stage.dataset.liveAudit || '{}').participants?.new;
     if (recruit?.lifecycle !== 'arriving') return;
     sample.disconnect();
     window.arrivalFrame = recruit;
     document.querySelector('#officePause').click();
   });
   sample.observe(stage,{attributes:true,attributeFilter:['data-live-audit']});
   applyState(data);
 },state);
 await page.waitForFunction(() => !!window.arrivalFrame);
 assert.equal(await page.locator('#officeStage').getAttribute('data-recruitment-count'),'1');
 assert.equal(await page.locator('#officeStage').getAttribute('data-arriving-count'),'1');
 const arrival = await page.evaluate(() => window.arrivalFrame);
 assert.notDeepEqual(arrival.position,arrival.target);
 await page.screenshot({path:output+'/swarm-hq-recruiting.png',fullPage:true});
 await page.getByRole('button',{name:'继续动态',exact:true}).click();
 await push();assert.equal(await page.locator('#officeStage').getAttribute('data-recruitment-count'),'1');
 await page.waitForFunction(()=>document.querySelector('#officeStage').dataset.hiredCount==='1',null,{timeout:60000});
 const target=(await audit()).participants.new.target;
 // Task completion is a reusable colleague; dismissal is a separate decision.
 state.members.find(m=>m.id==='new').status='completed';await push();
 assert.equal(await page.locator('#officeStage').getAttribute('data-dismissal-count'),'0');
 await page.locator('#officePause[aria-pressed="false"]').click();
 state.members.find(m=>m.id==='new').employment='dismissed';await push();
 assert.equal(await page.locator('#officeStage').getAttribute('data-departing-count'),'1');
 assert.equal(await page.locator('#sideMembers').getByText('new',{exact:true}).count(),0);
 assert.equal(await page.locator('#sharedTarget option[value="new"]').count(),0);
 await page.waitForTimeout(200);assert.equal(await page.locator('#officeStage').getAttribute('data-departure-count'),'0');
 await push();assert.equal(await page.locator('#officeStage').getAttribute('data-dismissal-count'),'1');
 await page.screenshot({path:output+'/swarm-hq-dismissing.png',fullPage:true});
 await page.getByRole('button',{name:'继续动态',exact:true}).click();
 await page.waitForFunction(()=>document.querySelector('#officeStage').dataset.departureCount==='1',null,{timeout:60000});
 assert.equal(await page.locator('.office-person-label[data-full-name="new"]').count(),0);
 assert.equal(await page.locator('#metricMembers').textContent(),'2');
 await page.getByRole('tab',{name:'成员',exact:true}).click();
 assert.match(await page.locator('#cards').textContent(),/已解雇/);
 await page.getByRole('tab',{name:'像素工厂',exact:true}).click();
 console.log('recruitment, dismissal, pause, deduplication and history passed');
 // A freed seat can be assigned without moving the colleague who stays.
 state.members.push(worker('other'));await push();
 await page.waitForTimeout(600);assert.deepEqual((await audit()).participants.other.target,target);
 await page.waitForFunction(()=>document.querySelector('#officeStage').dataset.hiredCount==='2',null,{timeout:60000});
 // Rehire while leaving cancels that exit and returns the same identity to its desk.
 state.members.find(m=>m.id==='other').employment='dismissed';await push();
 state.members.find(m=>m.id==='other').employment='employed';await push();
 assert.equal(await page.locator('#officeStage').getAttribute('data-departing-count'),'0');
 await page.waitForFunction(()=>document.querySelector('#officeStage').dataset.hiredCount==='3',null,{timeout:60000});
 assert.equal(await page.locator('.office-person-label[data-full-name="other"]').count(),1);
 // Dismissing a sender also cancels its carried file; the peer remains at work.
 state.posts.push({id:'employment-file',kind:'submission',from:'other',to:['keeper'],submissionPath:'/isolated-test/packet.md',text:'隔离递件测试',at:new Date().toISOString()});await push();
 await page.waitForFunction(()=>JSON.parse(document.querySelector('#officeStage').dataset.liveAudit||'{}').participants?.other?.delivery != null,null,{timeout:10000});
 state.members.find(m=>m.id==='other').employment='dismissed';await push();
 await page.emulateMedia({reducedMotion:'reduce'});
 await page.waitForFunction(()=>document.querySelector('#officeStage').dataset.departingCount==='0');
 assert.equal(await page.locator('#officeStage').getAttribute('data-departure-count'),'2');
 state.members.push(worker('reduced'));await push();assert.equal(await page.locator('#officeStage').getAttribute('data-arriving-count'),'0');
 state.members=state.members.filter(m=>m.id!=='reduced');await push();
 assert.equal(await page.locator('#officeStage').getAttribute('data-departure-count'),'3');
 await page.reload();await page.waitForFunction(()=>document.querySelector('#officeStage').dataset.stageCount==='1');
 assert.equal(await page.locator('#officeStage').getAttribute('data-recruitment-count'),'0');
 assert.equal(await page.locator('#officeStage').getAttribute('data-agent-count'),'2');
 assert.deepEqual(errors,[]);
 fs.writeFileSync(output+'/swarm-hq-employment-check.json',JSON.stringify({passed:true,checks:['initial snapshot has no hiring replay','new member walks from entrance to desk','completion alone does not dismiss','dismissal walks out and frees seat','duplicate snapshots do not repeat','pause holds departure','departed member retained in history, omitted from mentions','released workstation reused','rehire during exit','dismissal cancels file delivery','reduced motion settles immediately','missing member departs','reload skips dismissed members'],errors},null,2));
 console.log('All employment browser checks passed');
 } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exit(1)});
