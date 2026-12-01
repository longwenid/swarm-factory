import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
const source = await readFile(new URL('../assets/office-layout.js', import.meta.url), 'utf8');
const { workflowStages, retainedStages, controlTransitionRoute, planOffice, workstationRoute, handoffRoute, isEmployed, companyEntrance, arrivalRoute, departureRoute } = await import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'));
const member = (id, stageId) => ({ id, stageId });
const stages = count => Array.from({ length: count }, (_, i) => ({ id: `stage-${i}`, title: `环节${i}`, members: Array.from({ length: i * 3 + 1 }, (_, j) => member(`${i}-${j}`, `stage-${i}`)) }));
for (const count of [0, 1, 2, 3, 7, 12]) {
  const plan = planOffice(stages(count));
  assert.equal(plan.rooms.length, count + 1);
  assert.equal(plan.rooms[0].id, '__control__');
  assert.equal(plan.stageCount, count);
  assert.equal(companyEntrance(plan).z, plan.bottom);
  assert.ok(plan.bottom - (plan.rooms.at(-1).back + plan.rooms.at(-1).d) < 1);
  for (const room of plan.rooms) {
    assert.equal(Math.sign(room.x), room.index % 2 ? 1 : -1);
    if (room.index % 2) { assert.equal(room.back, plan.rooms[room.index - 1].back); assert.equal(room.d, plan.rooms[room.index - 1].d); }
    if (room.members.length) assert.equal(room.stations.get(String(room.members[0].id)).x, room.x);
  }
  for (const room of plan.rooms) for (const station of room.stations.values()) {
    assert.ok(Math.abs(station.x - room.x) < room.w / 2 - 1);
    assert.ok(station.z > room.back + 2 && station.z + 1.1 < room.back + room.d);
  }
  for (let i = 2; i < plan.rooms.length; i++) assert.ok(plan.rooms[i].back > plan.rooms[i - 2].back + plan.rooms[i - 2].d);
}
const reservations = new Map(), base = stages(2);
const before = planOffice(base, reservations);
base[0].members.reverse(); base[1].members.push(member('new', 'stage-1'));
const after = planOffice(base, reservations);
assert.deepEqual(after.rooms[1].stations.get('0-0'), before.rooms[1].stations.get('0-0'));
base[0].members.push(...Array.from({ length: 12 }, (_, i) => member(`more-${i}`, 'stage-0')));
const expanded = planOffice(base, reservations);
assert.ok(expanded.rooms[1].d > before.rooms[1].d);
assert.deepEqual(expanded.rooms[1].stations.get('0-0'), before.rooms[1].stations.get('0-0'));
planOffice([], reservations); assert.equal(reservations.size, 1);
assert.equal(workflowStages({ members: [] }).length, 0);
assert.equal(workflowStages({ stages: [{ id: 'empty' }], members: [{ id: 'root', isRoot: true }, member('a', 'build'), member('b')] }).length, 3);
for (const origin of expanded.rooms[1].stations.values()) for (const destination of expanded.rooms[2].stations.values()) {
  const path = workstationRoute(origin, destination, true);
  assert.equal(path[2].x, 0); assert.equal(path[3].x, 0);
  assert.equal(path.at(-1).z, destination.z);
  assert.ok(Math.abs(path.at(-1).x - destination.x) < 1.5);
  // Each walking segment is axis aligned and crosses other columns only in the row aisle.
  const points = [origin, ...path];
  for (let i = 1; i < points.length; i++) assert.ok(points[i].x === points[i - 1].x || points[i].z === points[i - 1].z);
}
console.log('Layout checks passed: 0–12 stages, growth, stable reservations, ownership fallback, desk routes.');

assert.equal(isEmployed({ status: 'completed' }), true);
assert.equal(isEmployed({ employment: 'dismissed' }), false);
assert.equal(isEmployed({ isRoot: true, employment: 'dismissed' }), true);
assert.equal(workflowStages({ members: [{ id: 'gone', employment: 'dismissed' }] }).length, 0);
const team = [{ id: 'build', title: '实现', members: [member('a','build'),member('b','build'),member('c','build')] }];
const seats = new Map();
const occupied = planOffice(team,seats);
seats.get('build').delete('b');
team[0].members = [member('a','build'),member('c','build'),member('new','build')];
const rehired = planOffice(team,seats);
assert.deepEqual(rehired.rooms[1].stations.get('new'),occupied.rooms[1].stations.get('b'));
assert.deepEqual(rehired.rooms[1].stations.get('c'),occupied.rooms[1].stations.get('c'));
const destination = rehired.rooms[1].stations.get('new');
assert.deepEqual(arrivalRoute(rehired,destination)[0],companyEntrance(rehired));
assert.deepEqual(arrivalRoute(rehired,destination).at(-1),destination);
assert.deepEqual(departureRoute(rehired,destination).at(-1),companyEntrance(rehired));
console.log('Employment layout checks passed: explicit dismissal, slot reuse, entrance and exit routes.');

// Check actual table/wall/TV footprints, including the control cell and cancelled routes.
const geometry = planOffice(stages(3));
const control = geometry.rooms[0];
const executive = {...control.work,kind:'executive'};
const rest = {...control.rest,kind:'tv'};
const seatsToCheck = [executive,rest,...geometry.rooms.flatMap(r=>r.seats.map(p=>({...p,kind:'desk'})))];
const obstacles = geometry.rooms.flatMap(r=>[
  {x:r.x,z:r.back,hw:r.w/2,hd:.08,name:'back wall'},
  {x:r.x+Math.sign(r.x)*r.w/2,z:r.z,hw:.08,hd:r.d/2,name:'outer wall'},
  ...r.seats.map(p=>({x:p.x,z:p.z-.86,hw:.75,hd:.415,name:'worker table'}))
]);
obstacles.push({x:executive.x,z:executive.z-.98,hw:1.55,hd:.625,name:'control table'}, {x:rest.x,z:rest.z-2.1,hw:1.2,hd:.4,name:'TV'});
function assertWalk(origin,path) {
  const points=[origin,...path];
  for(let i=1;i<points.length;i++) {
    const a=points[i-1],b=points[i];
    assert.ok(Math.abs(a.x-b.x)<1e-6||Math.abs(a.z-b.z)<1e-6,'rectilinear route');
    const steps=Math.max(1,Math.ceil(Math.hypot(b.x-a.x,b.z-a.z)/.1));
    for(let j=0;j<=steps;j++) {
      const x=a.x+(b.x-a.x)*j/steps,z=a.z+(b.z-a.z)*j/steps;
      for(const o of obstacles) assert.ok(!(Math.abs(x-o.x)<o.hw+.24 && Math.abs(z-o.z)<o.hd+.24),`${o.name} collision at ${x},${z}`);
    }
  }
}
for(const a of seatsToCheck) for(const b of seatsToCheck) {
  const route=workstationRoute(a,b,true,b.kind,a.kind,geometry);
  assertWalk(a,route);
  // A dismissal or retarget halfway along any segment must rejoin the aisle safely.
  for(let i=0;i<route.length;i++) {
    const previous=i?route[i-1]:a;
    const midpoint={x:(previous.x+route[i].x)/2,z:(previous.z+route[i].z)/2};
    assertWalk(midpoint,departureRoute(geometry,midpoint));
    assertWalk(midpoint,workstationRoute(midpoint,a,false,a.kind,a.kind,geometry));
  }
}
for(const seat of seatsToCheck.filter(x=>x.kind==='desk')) assertWalk(companyEntrance(geometry),arrivalRoute(geometry,seat));
console.log('Geometry checks passed: control work/rest, all tables/walls/TV, all desk transfers, arrival, cancellation midpoint departure and return.');

const row = geometry.rooms[2].seats[0].z + 1.1;
const hallwaySender = {x:-3,z:row}, hallwayRecipient = {x:3,z:row};
assert.deepEqual(handoffRoute(geometry,hallwaySender,hallwayRecipient),[{x:1.85,z:row}]);
assert.deepEqual(handoffRoute(geometry,{x:0,z:row},{x:0,z:row+3}),[{x:0,z:row+1.85}]);
assert.deepEqual(handoffRoute(geometry,{x:.6,z:row},{x:1.5,z:row}),[]);
const movingRoot = {x:(executive.x + rest.x)/2,z:executive.z};
assert.equal(handoffRoute(geometry,executive,movingRoot).length,1);
for (const origin of [hallwaySender, hallwayRecipient, movingRoot, ...seatsToCheck]) {
  for (const recipient of [hallwaySender, hallwayRecipient, movingRoot, ...seatsToCheck]) {
    const route = handoffRoute(geometry,origin,recipient);
    assertWalk(origin,route);
    const end = route.at(-1) || origin;
    assert.ok(Math.hypot(end.x-recipient.x,end.z-recipient.z)<=1.15+1e-6);
  }
}
console.log('Live handoff routes passed: direct encounters in the aisle, hallway and control strip, with safe passing distance.');

// A room and its physical desks outlive their occupants; declarations are separate.
const stockBoard = { stages: [{id:'stock',title:'保留房间'}], members:[member('old','stock')] };
const stockSlots = new Map();
const stocked = planOffice(retainedStages(stockBoard),stockSlots);
const oldSeat = stocked.rooms[1].stations.get('old');
const stock = stocked.rooms.slice(1).map(({id,title,declared,seatCount})=>({id,title,declared,seatCount}));
stockBoard.members[0].employment='dismissed';stockSlots.get('stock').delete('old');
const vacant = planOffice(retainedStages(stockBoard,stock),stockSlots);
assert.equal(vacant.rooms[1].seats.length,3);assert.equal(vacant.rooms[1].stations.size,0);
stockBoard.members.push(member('replacement','stock'));
const reused = planOffice(retainedStages(stockBoard,stock),stockSlots);
assert.deepEqual(reused.rooms[1].stations.get('replacement'),oldSeat);
stockBoard.members=[];stockBoard.stages=[];
assert.equal(retainedStages(stockBoard,stock).length,0,'only explicit declaration removal removes declared inventory');
const implicitStock=[{id:'__unassigned__',title:'待分配环节',declared:false,seatCount:3}];
assert.equal(planOffice(retainedStages(stockBoard,implicitStock)).rooms[1].seats.length,3);
for(const [origin,destination] of [[executive,rest],[rest,executive]]) {
  const direct=controlTransitionRoute(geometry,origin,destination);
  assert.equal(direct.length,1);assertWalk(origin,direct);
  const midpoint={x:(origin.x+destination.x)/2,z:origin.z};
  const changed=controlTransitionRoute(geometry,midpoint,origin);
  assert.equal(changed.length,1);assertWalk(midpoint,changed);
}
console.log('Inventory and control relocation passed: retained empty desks, freed occupancy/reuse, explicit room removal, direct TV routes and midway reversals.');

// Fresh declarations and legacy zero-seat inventory still have a physical first row.
const emptyBoard = {stages:[{id:'fresh',title:'首次空房'}],members:[]};
for (const inventory of [[],[{id:'fresh',title:'首次空房',declared:true,seatCount:0}]]) {
  const fresh = planOffice(retainedStages(emptyBoard,inventory));
  assert.equal(fresh.rooms[0].seatCount,0,'control uses its dedicated furniture');
  assert.equal(fresh.rooms[1].seats.length,3);
  assert.equal(fresh.rooms[1].stations.size,0,'empty furniture never creates an agent');
}
const peakBoard = {stages:[{id:'peak'}],members:Array.from({length:8},(_,i)=>member('peak-'+i,'peak'))};
const peakSlots = new Map(), peak = planOffice(retainedStages(peakBoard),peakSlots);
const peakStock = peak.rooms.slice(1).map(({id,title,declared,seatCount})=>({id,title,declared,seatCount}));
peakBoard.members=[];peakSlots.get('peak').clear();
const afterPeak = planOffice(retainedStages(peakBoard,peakStock),peakSlots);
assert.equal(afterPeak.rooms[1].seats.length,8);
assert.equal(afterPeak.rooms[1].d,peak.rooms[1].d);
console.log('Fresh empty room, legacy zero-seat migration and multirow capacity retention passed.');
