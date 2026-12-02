// Pure layout model shared by the scene and geometry checks.
export const STAGE_COLORS = [0xee976b, 0x84bdb6, 0xe5bd74, 0x90aacd, 0xc8a5ba, 0xa3b686];

export const isEmployed = member => !!member.isRoot || member.employment !== 'dismissed';

export function workflowStages(board) {
  const stages = new Map();
  for (const stage of board.stages || []) {
    if (stage?.id == null || stages.has(String(stage.id))) continue;
    const id = String(stage.id);
    stages.set(id, { id, title: String(stage.title || stage.name || id), members: [] });
  }
  for (const member of board.members || []) {
    if (member.isRoot || member.id == null || !isEmployed(member)) continue;
    const id = String(member.stageId || '__unassigned__');
    if (!stages.has(id)) stages.set(id, { id, title: String(member.stageTitle || (id === '__unassigned__' ? '待分配环节' : id)), members: [] });
    stages.get(id).members.push(member);
  }
  return [...stages.values()];
}

// Retain physical rooms separately from employment. Only removing a declared stage
// removes its inventory; the automatically generated holding room is not a declaration.
export function retainedStages(board, inventory = []) {
  const live = workflowStages(board), declared = new Set((board.stages || []).map(stage => String(stage.id)).filter(id => id !== '__unassigned__'));
  const prior = new Map(inventory.map(room => [room.id, room]));
  const result = live.map(stage => ({ ...stage, declared: declared.has(stage.id), seatCount: prior.get(stage.id)?.seatCount || 0 }));
  for (let index = 0; index < inventory.length; index++) {
    const room = inventory[index];
    if (result.some(stage => stage.id === room.id) || (room.declared && !declared.has(room.id))) continue;
    result.splice(Math.min(index, result.length), 0, { ...room, members: [] });
  }
  return result;
}

export function planOffice(stages, reservations = new Map()) {
  const roomWidth = 11.4, hallway = 3.2, rowGap = 1.4, deskDX = 3.35, deskDZ = 3.6;
  const live = new Set(['__control__', ...stages.map(stage => stage.id)]);
  for (const id of reservations.keys()) if (!live.has(id)) reservations.delete(id);
  const cells = [{ id: '__control__', title: '主控', members: [], isControl: true }, ...stages];
  const rooms = cells.map((stage, index) => {
    if (!reservations.has(stage.id)) reservations.set(stage.id, new Map());
    const slots = reservations.get(stage.id);
    for (const member of stage.members) if (!slots.has(String(member.id))) {
      const occupied = new Set(slots.values());
      let slot = 0; while (occupied.has(slot)) slot++;
      slots.set(String(member.id), slot);
    }
    // Every built workflow room starts furnished, even on a cache-free first visit.
    // Capacity is inventory, independent of occupants; the control cell has its own desk/TV.
    const capacity = Math.max(stage.isControl ? 0 : 3, stage.seatCount || 0, ...[...slots.values()].map(slot => slot + 1), 0);
    const rows = Math.max(1, Math.ceil(capacity / 3));
    return { ...stage, index, x: (index % 2 ? 1 : -1) * (hallway / 2 + roomWidth / 2), w: roomWidth,
      seatCount: capacity, seats: [], d: 6.2 + (rows - 1) * deskDZ, color: STAGE_COLORS[index % STAGE_COLORS.length], slots, stations: new Map() };
  });
  let back = 0;
  for (let i = 0; i < rooms.length; i += 2) {
    const depth = Math.max(rooms[i].d, rooms[i + 1]?.d || 0);
    for (const room of rooms.slice(i, i + 2)) {
      room.d = depth; room.back = back; room.z = back + depth / 2;
      for (let slot = 0; slot < room.seatCount; slot++) room.seats.push({
        x: room.x + [0, -1, 1][slot % 3] * deskDX, z: back + 3.2 + Math.floor(slot / 3) * deskDZ
      });
      for (const [id, slot] of room.slots) room.stations.set(id, room.seats[slot]);
    }
    back += depth + rowGap;
  }
  const control = rooms[0];
  control.work = { x: control.x - 2.2, z: control.back + 3.2 };
  control.rest = { x: control.x + 2.6, z: control.back + 3.2 };
  const lastRoomFront = back - rowGap;
  return { rooms, stageCount: stages.length, hallway, west: -13.3, east: rooms.length > 1 ? 13.3 : 1.6,
    top: -.4, bottom: lastRoomFront + .55 };
}

// The shared arrival/departure point sits on the outside edge, without a fake lobby or door.
export const companyEntrance = plan => ({ x: 0, z: plan.bottom });

export function arrivalRoute(plan, destination) {
  const gate = companyEntrance(plan);
  return [gate, { x: 0, z: destination.z + 1.1 },
    { x: destination.x + 1.15, z: destination.z + 1.1 },
    { x: destination.x + 1.15, z: destination.z }, { x: destination.x, z: destination.z }];
}

// Join the spine from any point along an existing route, including a cancelled delivery.
function hallwayExit(plan, origin, kind = 'desk') {
  if (Math.abs(origin.x) < .02) return [{ x: 0, z: origin.z }];
  const anchors = plan.rooms.flatMap(room => room.seats.map(point => ({ ...point, kind: 'desk' })));
  const root = plan.rooms[0];
  anchors.push({ ...root.work, kind: 'executive' }, { ...root.rest, kind: 'tv' });
  if (anchors.some(point => Math.abs(origin.z - point.z - 1.1) < .02)) return [{ x: 0, z: origin.z }];
  for (const point of anchors) {
    const side = point.x + (point.kind === 'executive' ? 2 : 1.15), aisle = point.z + 1.1;
    if ((Math.abs(origin.z - point.z) < .02 && origin.x >= point.x - .02 && origin.x <= side + .02)
      || (Math.abs(origin.x - side) < .02 && origin.z >= point.z - .02 && origin.z <= aisle + .02)) {
      return [{ x: side, z: origin.z }, { x: side, z: aisle }, { x: 0, z: aisle }];
    }
  }
  if (Math.abs(origin.z - root.work.z) < .02 && origin.x > root.work.x + 2 && origin.x < root.rest.x) {
    const side = root.work.x + 2, aisle = root.work.z + 1.1;
    return [{ x: side, z: origin.z }, { x: side, z: aisle }, { x: 0, z: aisle }];
  }
  // Newly settled snapshots use their own seat geometry.
  const side = origin.x + (kind === 'executive' ? 2 : 1.15);
  return [{ x: side, z: origin.z }, { x: side, z: origin.z + 1.1 }, { x: 0, z: origin.z + 1.1 }];
}

export function departureRoute(plan, origin) {
  return [...hallwayExit(plan, origin), companyEntrance(plan)];
}

export function handoffRoute(plan, origin, recipient) {
  const control = plan.rooms[0];
  const inControlStrip = point => point.z === control.work.z && point.x >= control.work.x && point.x <= control.rest.x + 1.15;
  const viaHallway = inControlStrip(origin) && inControlStrip(recipient) ? [] : [hallwayExit(plan, origin), hallwayExit(plan, recipient).reverse()].flat();
  const path = [];
  for (const point of [origin, ...viaHallway, recipient]) {
    const previous = path.at(-1), before = path.at(-2);
    // Collapse overlapping aisles and corridors, including an out-and-back at their junction.
    if (before && ((before.x === previous.x && previous.x === point.x) || (before.z === previous.z && previous.z === point.z))) path.pop();
    if (path.at(-1)?.x !== point.x || path.at(-1)?.z !== point.z) path.push(point);
  }
  // Stop within passing distance along the walkable path, including in a side aisle.
  let gap = 1.15;
  for (let i = path.length - 1; i > 0; i--) {
    const end = path[i], start = path[i - 1];
    const length = Math.hypot(end.x - start.x, end.z - start.z);
    if (length > gap) {
      const fraction = gap / length;
      return [...path.slice(1, i), { x: end.x + (start.x - end.x) * fraction, z: end.z + (start.z - end.z) * fraction }];
    }
    gap -= length;
  }
  return [];
}

// Row aisles join the central hallway; no route cuts through another workstation.
export function workstationRoute(origin, destination, visiting = false, destinationKind = 'desk', originKind = 'desk', plan = null) {
  const exitX = origin.x + (originKind === 'executive' ? 2 : 1.15);
  const entryX = destination.x + (destinationKind === 'executive' ? 2 : 1.15);
  const exitZ = origin.z + 1.1;
  const entryZ = destination.z + 1.1;
  const exit = plan ? hallwayExit(plan, origin, originKind) : [{ x: exitX, z: origin.z }, { x: exitX, z: exitZ }, { x: 0, z: exitZ }];
  const sameRoom = plan?.rooms.find(room => [origin, destination].every(point => Math.abs(point.x - room.x) < room.w / 2 && point.z > room.back && point.z < room.back + room.d));
  if (sameRoom && Math.abs(exit.at(-1).z - entryZ) < .02) {
    // Work/rest and same-row handoffs stay inside their cell's clear aisle.
    return [...exit.slice(0, -1), { x: entryX, z: entryZ }, { x: entryX, z: destination.z }, { x: visiting ? entryX : destination.x, z: destination.z }];
  }
  return [
    ...exit,
    { x: 0, z: entryZ }, { x: entryX, z: entryZ }, { x: entryX, z: destination.z },
    { x: visiting ? entryX : destination.x, z: destination.z }
  ];
}

// The control desk and TV chair share a clear side-to-side strip. This is a
// relocation route, not a courier's visit around a recipient's chair.
export function controlTransitionRoute(plan, origin, destination) {
  const room = plan.rooms[0], z = room.work.z;
  const inside = point => Math.abs(point.x - room.x) < room.w / 2 && point.z >= z - .02 && point.z <= z + 1.12;
  if (!inside(origin) || !inside(destination)) return null;
  if (Math.abs(origin.z - z) < .02) return [{ x: destination.x, z }];
  const exit = hallwayExit(plan, origin);
  const side = destination.x === room.work.x ? destination.x + 2 : destination.x - 1.15;
  return [...exit.slice(0, -1), { x: side, z: z + 1.1 }, { x: side, z }, { x: destination.x, z }];
}
