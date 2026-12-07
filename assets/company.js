import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { retainedStages, controlTransitionRoute, planOffice, workstationRoute, handoffRoute, isEmployed, companyEntrance, arrivalRoute, departureRoute } from './office-layout.js';
import { officeStyles } from './office-styles.js';
import { createProps } from './office-props.js';
import { buildActorModel } from './office-actor.js';

// This scene is a view of the board's real members; it never creates demo workers.
const stage = document.getElementById('officeStage');
const hint = document.getElementById('officeHint');
const say = (message) => { if (hint) hint.textContent = message; };
if (stage) startOffice();

function startOffice() {
  const grid = { west: -6.5, east: 6.5, currentTop: -.8, bottom: 7, edge: 0 };
  let floorWidth = grid.east - grid.west;
  const rooms = Object.create(null), reservations = new Map();
  let layoutSignature = '', officePlan = null;
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'low-power' });
  } catch (error) {
    stage.dataset.webglState = 'failed';
    stage.dataset.animationState = 'unavailable';
    say('当前设备无法启动 3D 场景，请使用成员列表查看真实进度。');
    return;
  }
  const style = document.createElement('style');
  style.textContent = officeStyles;
  stage.append(style);
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping; renderer.toneMappingExposure = 1.0;
  renderer.domElement.setAttribute('aria-label', '像素车间，拖动平移、滚轮缩放、点击子成员查看会话');
  renderer.domElement.setAttribute('role', 'img');
  renderer.domElement.tabIndex = 0;
  stage.append(renderer.domElement);
  stage.dataset.webglState = 'ready';
  stage.dataset.agentCount = '0';
  stage.dataset.animationState = 'running';
  stage.dataset.renderCount = '0';
  const labels = document.createElement('div');
  labels.className = 'office-label-layer';
  stage.append(labels);
  const sleepLabels = new Map(), waitLabels = new Map(), alertLabels = new Map();
  const taskTooltip = document.createElement('div'); taskTooltip.id = 'officeTaskTooltip'; taskTooltip.className = 'office-task-tooltip'; taskTooltip.setAttribute('role', 'tooltip'); taskTooltip.hidden = true;
  const tooltipName = document.createElement('strong'), tooltipTask = document.createElement('p'); taskTooltip.append(tooltipName, tooltipTask); document.body.append(taskTooltip);
  const empty = document.createElement('div');
  empty.className = 'office-empty';
  empty.textContent = '尚无在职成员';
  stage.append(empty);

  const scene = new THREE.Scene();
  renderer.setClearColor(0x000000, 0);
  scene.fog = new THREE.Fog(0xffffff, 70, 150);
  const palettes = {
    light: { sky: 0xfff1db, bounce: 0xb3bac4, sun: 0xffe7c7, rim: 0xffe0bd, fill: 0xc7ddec,
      plinth: 0x596f7d, brick: 0xc18b69, floor: 0xd3c8a7, joint: 0xb1a88d, hall: 0x738a91,
      glass: 0x80b7bb, reflection: 0xc7e0d7, floorInk: '#7a725c', signEdge: 0x2f4153, signFace: '#27394a', signInk: '#ffefcf' },
    dark: { sky: 0xa9c7ef, bounce: 0x4a4c66, sun: 0xffdbb4, rim: 0x91adc9, fill: 0x9bb7d6,
      plinth: 0x354655, brick: 0x9b6d58, floor: 0x8c958f, joint: 0x737e7d, hall: 0x4c6375,
      glass: 0xf2c883, reflection: 0xf8e1b7, floorInk: '#ced4cc', signEdge: 0x233448, signFace: '#243347', signInk: '#fff0cb' }
  };
  let palette;
  // Keep every dynamically added room visible at the overview scale.
  const camera = new THREE.OrthographicCamera(-17, 17, 13, -13, 0.1, 1000);
  const controls = new OrbitControls(camera, stage);
  controls.mouseButtons.LEFT = THREE.MOUSE.PAN;
  controls.mouseButtons.RIGHT = THREE.MOUSE.ROTATE;
  controls.touches.ONE = THREE.TOUCH.PAN;
  controls.touches.TWO = THREE.TOUCH.DOLLY_ROTATE;
  controls.screenSpacePanning = true;
  controls.minZoom = .55;
  controls.maxZoom = 16;
  controls.minPolarAngle = .18;
  controls.maxPolarAngle = Math.PI * .47;
  let overview = true;
  const home = () => {
    overview = true;
    const distance = Math.max(1, Math.hypot(floorWidth, grid.bottom - grid.currentTop) / 50);
    controls.target.set((grid.west + grid.east) / 2, 1.1, (grid.currentTop + grid.bottom) / 2);
    camera.position.copy(controls.target).add(new THREE.Vector3(19, 30, 37).multiplyScalar(distance));
    camera.zoom = 1;
    camera.far = Math.max(1000, 150 * distance);
    scene.fog.near = 70 * distance; scene.fog.far = 150 * distance;
    document.querySelectorAll('#officeRooms button').forEach(button => button.setAttribute('aria-pressed', 'false'));
    camera.updateProjectionMatrix();
    controls.update();
    if (officePlan) resize();
    needsFrame = true;
  };
  let needsFrame = true;
  home();
  const skylight = new THREE.HemisphereLight(0xffffff, 0xffffff, 1.65);
  scene.add(skylight);
  const sun = new THREE.DirectionalLight(0xffffff, 2.55);
  sun.position.set(-10, 22, 16);
  sun.castShadow = true;
  sun.shadow.mapSize.set(1024, 1024);
  Object.assign(sun.shadow.camera, { left: -26, right: 26, top: 26, bottom: -26, near: 1, far: 90 });
  sun.shadow.camera.updateProjectionMatrix();
  sun.shadow.bias = -.0006;
  sun.shadow.normalBias = .04;
  scene.add(sun);
  const rim = new THREE.DirectionalLight(0xffffff, .7); rim.position.set(-14, 6, -16); scene.add(rim);
  const fill = new THREE.DirectionalLight(0xffffff, 1.3);
  fill.position.set(16, 8, -12);
  scene.add(fill);

  const materials = new Map();
  const boxGeometry = new THREE.BoxGeometry(1, 1, 1);
  const cylinderGeometry = new THREE.CylinderGeometry(1, 1, 1, 8);
  const mat = (color, glow = false) => {
    const key = `${color}:${glow}`;
    if (!materials.has(key)) materials.set(key, new THREE.MeshStandardMaterial({ color, roughness: .84, metalness: 0, ...(glow ? { emissive: color, emissiveIntensity: .4 } : {}) }));
    return materials.get(key);
  };
  const box = (parent, x, y, z, w, h, d, color, shadow = true) => {
    const mesh = new THREE.Mesh(boxGeometry, mat(color));
    mesh.position.set(x, y, z); mesh.scale.set(w, h, d);
    mesh.castShadow = shadow; mesh.receiveShadow = true; parent.add(mesh); return mesh;
  };
  const glow = (parent, x, y, z, w, h, d, color) => { const m = box(parent, x, y, z, w, h, d, color, false); m.material = mat(color, true); return m; };
  const cylinder = (parent, x, y, z, r, h, color) => {
    const mesh = new THREE.Mesh(cylinderGeometry, mat(color));
    mesh.position.set(x, y, z); mesh.scale.set(r, h, r); mesh.castShadow = true; mesh.receiveShadow = true; parent.add(mesh); return mesh;
  };
  const staticGroup = new THREE.Group(); scene.add(staticGroup);
  const textTextures = [];
  const layoutMaterials = [];
  const { workshopShell, boiler, printingPress, inkRack, proofingPress, paperStock, floorMark, desk, officeChair, executiveDesk } =
    createProps({ THREE, box, glow, cylinder, boxGeometry, staticGroup, textTextures, layoutMaterials });

  // The transparent ground receives shadows and lets the drafting grid show through.
  const ground = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), new THREE.ShadowMaterial({ opacity: .19 }));
  ground.rotation.x = -Math.PI / 2; ground.receiveShadow = true; scene.add(ground, sun.target);

  let proofSheet = null;
  function clearArchitecture() {
    proofSheet?.removeFromParent();
    for (const child of staticGroup.children) if (child.isInstancedMesh) child.dispose();
    staticGroup.clear();
    for (const texture of textTextures.splice(0)) texture.dispose();
    for (const material of layoutMaterials.splice(0)) material.dispose();
  }
  function batchArchitecture() {
    // Solid blocks share geometry and differ only in colour. Keep textured signs separate.
    staticGroup.updateMatrixWorld(true);
    const batches = new Map();
    staticGroup.traverse(mesh => {
      if (!mesh.isMesh || !mesh.material.isMeshStandardMaterial || mesh.material.emissive.getHex()) return;
      const key = mesh.geometry.uuid + mesh.castShadow;
      if (!batches.has(key)) batches.set(key, []);
      batches.get(key).push(mesh);
    });
    for (const meshes of batches.values()) {
      const batch = new THREE.InstancedMesh(meshes[0].geometry, mat(0xffffff), meshes.length);
      batch.castShadow = meshes[0].castShadow; batch.receiveShadow = true;
      meshes.forEach((mesh, index) => {
        batch.setMatrixAt(index, mesh.matrixWorld); batch.setColorAt(index, mesh.material.color);
        mesh.removeFromParent();
      });
      staticGroup.add(batch);
    }
  }
  function buildArchitecture(plan) {
    clearArchitecture();
    const centerZ = (grid.currentTop + grid.bottom) / 2, depth = grid.bottom - grid.currentTop;
    const centerX = (grid.west + grid.east) / 2;
    ground.position.set(centerX, -.96, centerZ); ground.scale.set(floorWidth + 48, depth + 48, 1);
    sun.target.position.set(centerX, 0, centerZ);
    sun.position.set(centerX - 12, 23, centerZ + 15);
    const span = Math.max(17, Math.hypot(floorWidth, depth) / 2 + 4);
    Object.assign(sun.shadow.camera, { left: -span, right: span, top: span, bottom: -span, far: span + 65 });
    sun.shadow.camera.updateProjectionMatrix();

    box(staticGroup, 0, -.44, centerZ, plan.hallway, .90, depth, palette.plinth);
    box(staticGroup, 0, .025, centerZ, plan.hallway, .08, depth, palette.hall);
    for (const side of [-1,1]) {
      box(staticGroup, side * 1.36, .072, centerZ, .09, .012, depth - .15, 0xf1ce88, false);
    }
    for (let z = plan.top + .8; z < plan.bottom - .6; z += 1.7)
      box(staticGroup, 0, .076, z, .09, .012, .62, 0xf3ddaa, false);
    for (const room of plan.rooms) {
      box(staticGroup, room.x, -.47, room.z, room.w, .91, room.d, palette.plinth);
      box(staticGroup, room.x, -.72, room.z, room.w + .12, .14, room.d + .12, 0x34495d);
      const floor = new THREE.Color(palette.floor).lerp(new THREE.Color(room.color), .12);
      box(staticGroup, room.x, -.017, room.z, room.w + .07, .16, room.d + .07, floor.getHex());
      workshopShell(room, palette);
      if (room.isControl) {
        boiler(room);
        proofSheet = proofingPress(room);
        scene.add(proofSheet);
      } else {
        printingPress(room);
        paperStock(room);
      }
      floorMark(room, palette);
      inkRack(room);
    }
    const gate = companyEntrance(plan);
    box(staticGroup, 0, .079, gate.z - .34, 2.55, .018, .52, 0x33495b);
    for (let i = -3; i <= 3; i++) {
      const stripe = box(staticGroup, i * .33, .093, gate.z - .34, .15, .012, .44, 0xf2bb70, false);
      stripe.rotation.y = -.42;
    }
    batchArchitecture();
  }

  // A cabinet-mounted waveform monitor faces the control room's break chair.
  const television = new THREE.Group(); scene.add(television);
  box(television, 0, .40, 0, 2.30, .8, .77, 0x465967);
  box(television, 0, .83, 0, 2.40, .12, .85, 0xdab98d);
  box(television, 0, 1.49, 0, 2.18, 1.28, .40, 0x344859);
  glow(television, -.05, 1.50, .217, 1.85, .96, .05, 0x304e59);
  const tvPixels = [];
  for (let i = 0; i < 9; i++) {
    const pixel = glow(television, -.79 + i * .18, 1.48, .25, .12, .35, .023, i < 6 ? 0xb7d6af : 0xe7a069);
    tvPixels.push(pixel);
  }
  let lastTVBeat = -1;
  function updateTelevision() {
    if (reduced || paused || !active) return;
    const beat = Math.floor(elapsed * 2); if (beat === lastTVBeat) return; lastTVBeat = beat;
    tvPixels.forEach((pixel, index) => {
      pixel.scale.y = .14 + Math.abs(Math.sin(index * .81 + beat * .22)) * .53;
      pixel.position.y = 1.15 + pixel.scale.y / 2;
    });
    stage.dataset.tvFrame = String(beat);
  }

  const actors = new Map(), departingActors = new Map();
  let membersInitialized = false;
  stage.dataset.recruitmentCount = '0'; stage.dataset.departureCount = '0';
  stage.dataset.dismissalCount = '0'; stage.dataset.hiredCount = '0';
  const actorGroup = new THREE.Group(); scene.add(actorGroup);
  const edgeGroup = new THREE.Group(); scene.add(edgeGroup);
  const raycaster = new THREE.Raycaster();
  const pointer = new THREE.Vector2();
  const projected = new THREE.Vector3();
  let board = { members: [], edges: [] };
  let selectedId = null;
  let hoveredId = null;
  let paused = false;
  // The module can arrive after the tab switch event; the panel is authoritative.
  const officeIsVisible = () => !document.hidden && !document.getElementById('officePanel')?.hidden;
  let active = officeIsVisible();
  let contextLost = false;
  let raf = 0;
  let lastFrame = 0;
  let lastTime = performance.now();
  let elapsed = 0;
  let width = 1, height = 1;
  const media = window.matchMedia('(prefers-reduced-motion: reduce)');
  let reduced = media.matches;
  const statusNames = { working: '工作中', waiting: '等待中', completed: '已完成', stopped: '已停止', error: '需要关注' };
  const nameSegments = typeof Intl.Segmenter === 'function' ? new Intl.Segmenter(undefined, { granularity: 'grapheme' }) : null;
  function shortName(name) {
    if (!nameSegments) return Array.from(name).slice(0, 6).join('');
    return Array.from(nameSegments.segment(name), part => part.segment).slice(0, 6).join('');
  }
  const colorByStatus = { working: 0x4dffc4, waiting: 0x9db8ff, completed: 0xffd666, stopped: 0x7b8794, error: 0xff6b5f };
  const hash = (value) => { let h = 2166136261; for (const c of String(value)) h = Math.imul(h ^ c.charCodeAt(0), 16777619); return h >>> 0; };
  const isDormant = (m) => !m.isRoot && ['completed', 'stopped'].includes(m.status);
  const rootIdle = (m) => !!m.isRoot && ['waiting', 'completed', 'stopped'].includes(m.status);
  const roomFor = (m) => m.isRoot ? '__control__' : String(m.stageId || '__unassigned__');

  const personalStations = new Map(), seatFurniture = new Map();
  let inventoryRooms = [], inventoryKey = null;
  function restoreInventory() {
    const key = board.runId ? 'swarm-hq-layout-v1:' + JSON.stringify([board.runId, board.since || '']) : '';
    if (inventoryKey === key) return;
    inventoryKey = key; inventoryRooms = []; reservations.clear(); layoutSignature = '';
    for (const station of seatFurniture.values()) station.furniture.removeFromParent();
    seatFurniture.clear(); personalStations.clear();
    if (!key) return;
    try {
      const saved = JSON.parse(localStorage.getItem(key) || 'null');
      if (saved?.version !== 1 || !Array.isArray(saved.rooms)) return;
      const employed = new Map(board.members.filter(isEmployed).map(member => [String(member.id), roomFor(member)]));
      const seen = new Set();
      for (const room of saved.rooms.slice(0, 200)) {
        if (typeof room.id !== 'string' || room.id === '__control__' || seen.has(room.id) || typeof room.title !== 'string' || !Number.isInteger(room.seatCount) || room.seatCount < 0 || room.seatCount > 3000) continue;
        seen.add(room.id);
        inventoryRooms.push({ id: room.id, title: room.title, declared: room.declared === true, seatCount: room.seatCount });
        const slots = new Map(), occupied = new Set();
        for (const pair of (Array.isArray(room.slots) ? room.slots : [])) {
          if (!Array.isArray(pair)) continue;
          const [id, slot] = pair;
          if (employed.get(id) !== room.id || !Number.isInteger(slot) || slot < 0 || slot >= room.seatCount || occupied.has(slot)) continue;
          slots.set(id, slot); occupied.add(slot);
        }
        reservations.set(room.id, slots);
      }
    } catch { /* Storage is optional; real members remain the source of all actors. */ }
  }
  function persistInventory() {
    if (!inventoryKey) return;
    try {
      localStorage.setItem(inventoryKey, JSON.stringify({ version: 1, rooms: inventoryRooms.map(room => ({ ...room, slots: [...(reservations.get(room.id) || [])] })) }));
    } catch { /* A full or disabled browser store must not break the scene. */ }
  }
  const rootRest = { furniture: officeChair(), target: new THREE.Vector3(3.2, .09, 0), scale: 1, kind: 'tv' };
  const rootDesk = { furniture: executiveDesk(), target: new THREE.Vector3(), scale: 1, kind: 'executive' };
  scene.add(rootDesk.furniture, rootRest.furniture);
  function reservePersonalMembers() {
    restoreInventory();
    const stages = retainedStages(board, inventoryRooms);
    // Explicit stage deletion is independent of leaving. Keep its floor only while
    // a real colleague is still walking out, then honor the deletion.
    for (const room of officePlan?.rooms || []) {
      if (room.isControl || stages.some(stage => stage.id === room.id)) continue;
      if ([...departingActors.values()].some(actor => actor.room === room.id)) {
        stages.splice(Math.min(room.index - 1, stages.length), 0, { id: room.id, title: room.title, members: [], declared: true, seatCount: room.seatCount, pendingRemoval: true });
      }
    }
    for (const [roomId, slots] of reservations) for (const id of slots.keys()) {
      const actor = actors.get(id);
      if (actor && !actor.member.isRoot && roomFor(actor.member) !== roomId && !departingActors.has(id)) slots.delete(id);
    }
    const departureHomes = new Map([...departingActors.values()].map(actor => [actor.id, actor.homeStation?.target.clone()]));
    const signature = JSON.stringify(stages.map(stage => [stage.id, stage.title, stage.members.map(m => String(m.id)).sort(), stage.seatCount, !!stage.declared, !!stage.pendingRemoval]));
    if (signature === layoutSignature) {
      for (const actor of actors.values()) if (!actor.member.isRoot) actor.homeStation = personalStations.get(actor.id);
      persistInventory(); return;
    }
    layoutSignature = signature;
    officePlan = planOffice(stages, reservations);
    layoutSignature = JSON.stringify(officePlan.rooms.slice(1).map(room => [room.id, room.title, room.members.map(m => String(m.id)).sort(), room.seatCount, !!room.declared, !!room.pendingRemoval]));
    inventoryRooms = officePlan.rooms.filter(room => !room.isControl && !room.pendingRemoval).map(room => ({ id: room.id, title: room.title, declared: !!room.declared, seatCount: room.seatCount }));
    persistInventory();
    for (const key of Object.keys(rooms)) delete rooms[key];
    for (const room of officePlan.rooms) rooms[room.id] = room;
    grid.west = officePlan.west; grid.east = officePlan.east;
    grid.currentTop = officePlan.top; grid.bottom = officePlan.bottom;
    floorWidth = grid.east - grid.west;
    buildArchitecture(officePlan);
    const wantedSeats = new Set(), wantedMembers = new Set();
    for (const room of officePlan.rooms) {
      room.seats.forEach((position, slot) => {
        const key = JSON.stringify([room.id, slot]); wantedSeats.add(key);
        let station = seatFurniture.get(key);
        if (!station) {
          station = { target: new THREE.Vector3(), scale: 1, kind: 'desk' };
          seatFurniture.set(key, station);
        }
        if (station.color !== room.color) {
          station.furniture?.removeFromParent();
          station.furniture = desk(room.color); station.color = room.color;
          scene.add(station.furniture);
        }
        station.roomId = room.id; station.target.set(position.x, .09, position.z);
        station.furniture.position.set(position.x, .09, position.z - .86); station.furniture.rotation.y = Math.PI;
      });
      for (const member of room.members) {
        const id = String(member.id), slot = room.slots.get(id); wantedMembers.add(id);
        const station = seatFurniture.get(JSON.stringify([room.id, slot]));
        personalStations.set(id, station);
        const actor = actors.get(id); if (actor) actor.homeStation = station;
      }
    }
    for (const [key, station] of seatFurniture) if (!wantedSeats.has(key)) { station.furniture.removeFromParent(); seatFurniture.delete(key); }
    for (const id of personalStations.keys()) if (!wantedMembers.has(id) && !departingActors.has(id)) personalStations.delete(id);
    stage.dataset.workstationCount = String(seatFurniture.size);
    const control = officePlan.rooms[0];
    rootDesk.target.set(control.work.x, .09, control.work.z);
    rootRest.target.set(control.rest.x, .09, control.rest.z);
    rootDesk.furniture.position.set(rootDesk.target.x, .09, rootDesk.target.z - .98);
    rootDesk.furniture.rotation.y = Math.PI;
    rootRest.furniture.position.copy(rootRest.target);
    television.position.set(rootRest.target.x, .09, rootRest.target.z - 2.1);
    // Architecture moves atomically so existing actors never walk through newly placed walls.
    for (const actor of actors.values()) {
      const station = actor.member.isRoot ? (rootIdle(actor.member) ? rootRest : rootDesk) : actor.homeStation;
      if (!station) continue;
      if (actor.lifecycle === 'arriving') {
        actor.group.position.set(0, .09, companyEntrance(officePlan).z);
        actor.target.copy(station.target);
        actor.route = arrivalRoute(officePlan, station.target).map(point => new THREE.Vector3(point.x, .09, point.z));
      } else {
        actor.group.position.copy(station.target); actor.target.copy(station.target); actor.route = [];
      }
      if (actor.delivery) {
        const queue = deliveryQueues.get(actor.id) || [];
        queue.unshift({ id: actor.delivery.id, targets: actor.delivery.targets.slice(actor.delivery.index), expires: actor.delivery.expires });
        deliveryQueues.set(actor.id, queue); actor.delivery = null; actor.document.visible = false;
      }
    }
    for (const actor of departingActors.values()) {
      const position = rooms[actor.room]?.stations.get(actor.id), station = actor.homeStation;
      if (position && station) {
        station.target.set(position.x, .09, position.z);
        station.furniture.position.set(position.x, .09, position.z - .86);
        if (departureHomes.get(actor.id)?.distanceTo(station.target) > .05) actor.group.position.copy(station.target);
      }
      actor.target.set(0, .09, companyEntrance(officePlan).z);
      actor.route = departureRoute(officePlan, actor.group.position).map(point => new THREE.Vector3(point.x, .09, point.z));
    }
    stage.dataset.roomCount = String(officePlan.rooms.length);
    stage.dataset.stageCount = String(stages.length);
    stage.dataset.entrance = JSON.stringify(companyEntrance(officePlan));
    stage.dataset.rooms = JSON.stringify(officePlan.rooms.map(room => ({ id: room.id, title: room.title, members: room.isControl ? board.members.filter(m => m.isRoot).map(m => String(m.id)) : room.members.map(m => String(m.id)), x: room.x, z: room.z, w: room.w, d: room.d, seatCount: room.seatCount, occupiedSeats: room.members.length })));
    renderRoomNavigation(officePlan.rooms);
    if (overview) home(); else resize();
  }
  function renderRoomNavigation(stages) {
    const nav = document.getElementById('officeRooms'); if (!nav) return;
    nav.replaceChildren();
    if (!stages.length) { const note = document.createElement('span'); note.className = 'room-nav-empty'; note.textContent = '尚未添加工作环节'; nav.append(note); }
    stages.forEach((stageInfo, index) => {
      const button = document.createElement('button'); button.className = 'room-nav-item'; button.setAttribute('aria-pressed', 'false');
      button.style.setProperty('--room-color', '#' + rooms[stageInfo.id].color.toString(16).padStart(6, '0'));
      const number = document.createElement('span'); number.className = 'room-nav-number'; number.textContent = stageInfo.isControl ? 'HQ' : String(index).padStart(2, '0');
      const title = document.createElement('strong'); title.textContent = stageInfo.title;
      const count = document.createElement('small'); count.dataset.roomId = stageInfo.id;
      button.append(number, title, count); button.title = '定位到 ' + stageInfo.title;
      button.addEventListener('click', () => {
        const room = rooms[stageInfo.id]; if (!room) return;
        overview = false;
        nav.querySelectorAll('button').forEach(item => item.setAttribute('aria-pressed', String(item === button)));
        controls.target.set(room.x, .3, room.z);
        const distance = Math.max(1, Math.hypot(floorWidth, grid.bottom - grid.currentTop) / 50);
        camera.position.copy(controls.target).add(new THREE.Vector3(19, 30, 37).multiplyScalar(distance));
        controls.update();
        const view = camera.matrixWorld.elements;
        const projectedW = Math.abs(view[0]) * room.w + Math.abs(view[2]) * room.d;
        const projectedH = Math.abs(view[4]) * room.w + Math.abs(view[6]) * room.d + Math.abs(view[5]) * 2.8;
        camera.zoom = THREE.MathUtils.clamp(Math.min(camera.right * 2 / (projectedW + 2), camera.top * 2 / (projectedH + 2)), controls.minZoom, controls.maxZoom);
        camera.updateProjectionMatrix(); controls.update(); needsFrame = true; if (paused) renderOnce();
      });
      nav.append(button);
    });
  }
  function updateRoomCounts() {
    for (const node of document.querySelectorAll('#officeRooms small[data-room-id]')) {
      const members = board.members.filter(m => isEmployed(m) && roomFor(m) === node.dataset.roomId);
      node.textContent = `${members.length} 位成员 · ${members.filter(m => m.status === 'working').length} 工作中`;
    }
    const summary = document.getElementById('officeSummary');
    if (summary) summary.textContent = `主控 + ${officePlan?.stageCount || 0} 个环节 · ${[...actors.values()].filter(a => !a.member.isRoot).length} 位子 agent`;
  }
  // Old break payloads may still exist on disk; cancel them without inventing a new room.
  function cancelLegacyCoffee(actor) {
    if (!actor) return;
    const hadBreak = actor.coffee || actor.coffeeRequest;
    actor.coffee = null; actor.coffeeRequest = null; actor.isDrinkingCoffee = false; actor.cup.visible = false;
    if (hadBreak && !actor.delivery) {
      if (reduced || paused || actor.member.isRoot) { actor.group.position.copy(actor.target); actor.route = []; }
      else actor.route = routeToStation(actor, actor.target, actor.slotKind);
    }
  }

  const seenHandoffs = new Map(), deliveryQueues = new Map();
  let submissionsInitialized = false, completedDeliveries = 0;
  stage.dataset.deliveryCount = '0'; stage.dataset.lastDelivery = '';
  stage.dataset.phoneCount = '0'; stage.dataset.pickupCount = '0';
  stage.dataset.rootHandoffCount = '0'; stage.dataset.rootReturnCount = '0';
  function ingestSubmissions(posts) {
    if (!Array.isArray(posts)) return;
    const initial = !submissionsInitialized; submissionsInitialized = true;
    const now = Date.now();
    for (const [id, record] of seenHandoffs) if (record.at < now - 300000) seenHandoffs.delete(id);
    function enqueue(key, id, timestamp, sender, recipients, legacyBreak = false) {
      const at = Date.parse(timestamp);
      if (!Number.isFinite(at) || at < now - 300000 || !recipients.length) return;
      let record = seenHandoffs.get(key);
      if (!record) {
        record = { at, historical: initial, targets: new Set() };
        seenHandoffs.set(key, record);
      }
      if (record.historical || !actors.has(sender)) return;
      // A native spawn can precede its child's first telemetry snapshot.
      const targets = [...new Set(recipients.map(String))].filter(target => target !== sender && actors.has(target) && !record.targets.has(target));
      if (!targets.length) return;
      for (const target of targets) record.targets.add(target);
      if (legacyBreak) {
        for (const target of [sender, ...targets]) cancelLegacyCoffee(actors.get(target));
        return;
      }
      const queue = deliveryQueues.get(sender) || [];
      queue.push({ id, targets, expires: now + 120000 });
      deliveryQueues.set(sender, queue);
    }
    for (const post of posts) {
      if (!post || post.id == null || !Array.isArray(post.to)) continue;
      const shared = post.kind === 'submission' && !!post.submissionPath;
      if (!shared && !['assignment', 'message', 'result'].includes(post.kind)) continue;
      const id = String(post.id), delivery = post.delivery || {};
      const open = target => !['closed', 'replaced'].includes(delivery[target]?.status);
      enqueue(id, id, post.at, String(post.from), post.to.filter(open), shared && String(post.text || '').startsWith('[swarm:break coffee]'));
      if (shared) for (const [target, state] of Object.entries(delivery)) {
        if (!state.assignment || !open(target)) continue;
        const decision = delivery[state.assignment.fromTarget]?.resolution;
        if (decision?.replacement === target) {
          enqueue(JSON.stringify([id, target, state.assignment.at]), id, state.assignment.at, decision.owner, [target]);
        }
      }
    }
    for (const id of deliveryQueues.keys()) if (!actors.has(id)) deliveryQueues.delete(id);
  }
  const insideCoordination = v => {
    const room = officePlan?.rooms[0];
    return !!room && v.z >= room.back && v.z <= room.back + room.d && Math.abs(v.x - room.x) <= room.w / 2;
  };
  function routeToStation(actor, destination, destinationKind) {
    const atExecutive = actor.group.position.distanceTo(rootDesk.target) < .2;
    const toExecutive = destination.distanceTo(rootDesk.target) < .2;
    return workstationRoute(actor.group.position, destination, false,
      toExecutive ? 'executive' : destinationKind, atExecutive ? 'executive' : actor.slotKind, officePlan)
      .map(point => new THREE.Vector3(point.x, .09, point.z));
  }
  function returnFromDelivery(actor) {
    const delivery = actor.delivery; delivery.phase = 'return'; delivery.returnTarget = actor.target.clone();
    delivery.route = actor.group.position.distanceTo(actor.target) > .05 ? routeToStation(actor, actor.target, actor.slotKind) : [];
    actor.document.visible = false;
  }
  function approachRecipient(actor) {
    const delivery = actor.delivery;
    while (delivery.index < delivery.targets.length && !actors.has(delivery.targets[delivery.index])) delivery.index++;
    if (delivery.index >= delivery.targets.length) { returnFromDelivery(actor); return; }
    const recipient = actors.get(delivery.targets[delivery.index]);
    delivery.phase = 'outbound'; delivery.recipient = recipient.id;
    delivery.recipientPosition = recipient.group.position.clone();
    delivery.route = handoffRoute(officePlan, actor.group.position, delivery.recipientPosition)
      .map(point => new THREE.Vector3(point.x, .09, point.z));
  }
  function updateDelivery(actor, dt) {
    if (reduced) {
      if (actor.delivery) {
        const queue = deliveryQueues.get(actor.id) || [];
        queue.unshift({ id: actor.delivery.id, targets: actor.delivery.targets.slice(actor.delivery.index), expires: actor.delivery.expires });
        deliveryQueues.set(actor.id, queue); actor.delivery = null; actor.document.visible = false;
        actor.group.position.copy(actor.target); actor.route = [];
      }
      return;
    }
    if (paused || dt <= 0) return;
    if (!actor.delivery) {
      const queue = deliveryQueues.get(actor.id);
      while (queue?.length && queue[0].expires < Date.now()) queue.shift();
      if (!queue?.length || actor.coffee) return;
      actor.delivery = { ...queue.shift(), index: 0, phase: 'outbound', route: [], handed: 0 };
      approachRecipient(actor);
    }
    const delivery = actor.delivery;
    if (delivery.phase === 'return' && delivery.returnTarget.distanceTo(actor.target) > .05) returnFromDelivery(actor);
    if (delivery.phase === 'outbound' || delivery.phase === 'handoff') {
      const recipient = actors.get(delivery.recipient);
      if (!recipient) { delivery.index++; approachRecipient(actor); return; }
      if (delivery.recipientPosition.distanceTo(recipient.group.position) > .24) approachRecipient(actor);
      if (delivery.phase === 'outbound' && !delivery.route.length) { delivery.phase = 'handoff'; delivery.hold = 0; }
    }
    if (delivery.phase === 'handoff') {
      const recipient = actors.get(delivery.recipient);
      delivery.hold += dt;
      if (delivery.hold >= 1.1) {
        delivery.handed++;
        stage.dataset.deskHandoffCount = String(Number(stage.dataset.deskHandoffCount || 0) + 1);
        stage.dataset.lastDeskHandoff = JSON.stringify({ id: delivery.id, from: actor.id, to: recipient.id, room: recipient.room, desk: [recipient.target.x, recipient.target.z], position: [recipient.group.position.x, recipient.group.position.z], senderPosition: [actor.group.position.x, actor.group.position.z] });
        if (actor.member.isRoot) { stage.dataset.rootHandoffCount = String(Number(stage.dataset.rootHandoffCount) + 1); stage.dataset.lastRootHandoff = delivery.id; }
        delivery.index++;
        approachRecipient(actor);
      }
    } else if (delivery.phase === 'return' && !delivery.route.length) {
      delivery.phase = 'settling'; actor.route = [];
    } else if (delivery.phase === 'settling') {
      if (actor.group.position.distanceTo(actor.target) > .05) { returnFromDelivery(actor); return; }
      const sleepingStatus = !actor.member.isRoot && actor.slotKind === 'desk' && isDormant(actor.member);
      const seatedStatus = actor.slotKind !== 'queue' && !sleepingStatus && (actor.member.status === 'working' || ['waiting', 'completed', 'stopped'].includes(actor.member.status));
      if (sleepingStatus ? actor.isSleeping : !seatedStatus || actor.seated > .92) {
        if (delivery.handed) { stage.dataset.deliveryCount = String(++completedDeliveries); stage.dataset.lastDelivery = delivery.id; }
        if (actor.member.isRoot) { stage.dataset.rootReturnCount = String(Number(stage.dataset.rootReturnCount) + 1); stage.dataset.lastRootReturn = delivery.id; }
        actor.delivery = null; actor.document.visible = false;
      }
    }
  }

  function makeActor(member) {
    const seed = hash(member.id);
    const { group, body, head, phone, arms, elbows, legs, knees, shins, feet, cup, documentFolder, ring, select, alert } =
      buildActorModel({ THREE, box, colorByStatus, parent: actorGroup }, member, seed);
    const label = document.createElement(member.isRoot ? 'span' : 'button'); label.className = 'office-person-label';
    const name = document.createElement('strong'), detail = document.createElement('small'); label.append(name, detail); labels.append(label);
    const sleepLabel = document.createElement('span'); sleepLabel.className = 'office-sleep-label'; sleepLabel.textContent = 'zzz'; sleepLabel.hidden = true; sleepLabel.setAttribute('aria-hidden', 'true'); labels.append(sleepLabel); sleepLabels.set(String(member.id), sleepLabel);
    const waitLabel = document.createElement('span'); waitLabel.className = 'office-wait-label'; waitLabel.hidden = true; waitLabel.setAttribute('role', 'img'); waitLabel.setAttribute('aria-label', '等待中，坐在个人工位等候'); labels.append(waitLabel); waitLabels.set(String(member.id), waitLabel);
    const alertLabel = document.createElement('span'); alertLabel.className = 'office-alert-label'; alertLabel.textContent = '!'; alertLabel.hidden = true; alertLabel.setAttribute('role', 'img'); alertLabel.setAttribute('aria-label', '需要关注'); labels.append(alertLabel); alertLabels.set(String(member.id), alertLabel);
    label.dataset.memberId = String(member.id);
    if (member.isRoot) label.setAttribute('role', 'img');
    else label.addEventListener('click', event => { if (!event.detail) selectMember(String(member.id), false); });
    label.setAttribute('aria-describedby', 'officeTaskTooltip');
    const enter = () => { hoveredId = String(member.id); needsFrame = true; };
    const leave = () => { if (hoveredId === String(member.id)) hoveredId = null; needsFrame = true; };
    label.addEventListener('pointerenter', enter); label.addEventListener('pointerleave', leave);
    label.addEventListener('focus', enter); label.addEventListener('blur', leave);
    return { id: String(member.id), group, body, head, phone, arms, elbows, legs, knees, shins, feet, cup, document: documentFolder, ring, select, alert, label, name, detail, member, seed, room: null, route: [], target: new THREE.Vector3(), changedAt: elapsed, seated: 0 };
  }

  function disposeActor(actor) {
    actor.group.removeFromParent(); actor.label.remove();
    sleepLabels.get(actor.id)?.remove(); sleepLabels.delete(actor.id); waitLabels.get(actor.id)?.remove(); waitLabels.delete(actor.id);
    alertLabels.get(actor.id)?.remove(); alertLabels.delete(actor.id);
    actor.ring.geometry.dispose(); actor.ring.material.dispose(); actor.select.geometry.dispose(); actor.select.material.dispose();
  }
  function beginArrival(actor) {
    actor.lifecycle = 'arriving'; actor.label.dataset.lifecycle = 'arriving';
    const entrance = companyEntrance(officePlan);
    actor.group.position.set(entrance.x, .09, entrance.z);
    actor.seated = 0; actor.sleepBlend = 0;
    actor.route = arrivalRoute(officePlan, actor.target).map(point => new THREE.Vector3(point.x, .09, point.z));
    stage.dataset.recruitmentCount = String(Number(stage.dataset.recruitmentCount) + 1);
  }
  function beginDeparture(actor) {
    actors.delete(actor.id); departingActors.set(actor.id, actor);
    actor.lifecycle = 'leaving'; actor.label.dataset.lifecycle = 'leaving';
    actor.delivery = null; actor.document.visible = false; actor.coffee = null; actor.coffeeRequest = null;
    actor.select.visible = false; actor.label.classList.remove('selected');
    deliveryQueues.delete(actor.id);
    const entrance = companyEntrance(officePlan);
    actor.target.set(entrance.x, .09, entrance.z);
    actor.route = departureRoute(officePlan, actor.group.position).map(point => new THREE.Vector3(point.x, .09, point.z));
    stage.dataset.dismissalCount = String(Number(stage.dataset.dismissalCount) + 1);
  }
  function finishDeparture(actor) {
    departingActors.delete(actor.id); disposeActor(actor);
    personalStations.delete(actor.id);
    for (const slots of reservations.values()) slots.delete(actor.id);
    stage.dataset.departureCount = String(Number(stage.dataset.departureCount) + 1);
    stage.dataset.lastDeparture = actor.id;
    if (hoveredId === actor.id) hoveredId = null;
    reservePersonalMembers(); updateRoomCounts();
  }
  function advanceEmployment() {
    for (const actor of actors.values()) if (actor.lifecycle === 'arriving' && !actor.route.length) {
      actor.lifecycle = null; actor.label.dataset.lifecycle = '';
      stage.dataset.hiredCount = String(Number(stage.dataset.hiredCount) + 1);
      stage.dataset.lastHire = actor.id;
    }
    for (const actor of departingActors.values()) if (!actor.route.length) finishDeparture(actor);
  }
  function finishReducedEmployment() {
    for (const actor of actors.values()) if (actor.lifecycle === 'arriving') { actor.group.position.copy(actor.target); actor.route = []; }
    for (const actor of departingActors.values()) actor.route = [];
    advanceEmployment();
  }
  function updateEmploymentDisplay() {
    const arriving = [...actors.values()].filter(actor => actor.lifecycle === 'arriving').length;
    stage.dataset.arrivingCount = String(arriving); stage.dataset.departingCount = String(departingActors.size);
    stage.dataset.agentCount = String(actors.size); stage.dataset.visibleAgentCount = String(actors.size + departingActors.size);
    const note = document.getElementById('officeEmployment');
    const text = [arriving && `${arriving} 位新同事入职中`, departingActors.size && `${departingActors.size} 位成员离职中`].filter(Boolean).join(' · ');
    if (note && note.textContent !== text) note.textContent = text;
  }
  function deselectMember() {
    if (selectedId == null) return;
    selectedId = null;
    actors.forEach(a => { a.select.visible = false; a.label.classList.remove('selected'); });
    needsFrame = true; if (paused) renderOnce();
    window.dispatchEvent(new CustomEvent('swarm-select-member', { detail: { id: null } }));
  }
  function selectMember(id, focus) {
    const actor = actors.get(id); if (!actor || (!focus && actor.member.isRoot)) return;
    selectedId = id;
    actors.forEach((a) => { a.select.visible = a.id === id; a.label.classList.toggle('selected', a.id === id); });
    if (focus) {
      overview = false;
      controls.target.set(actor.group.position.x, .7, actor.group.position.z);
      camera.position.copy(controls.target).add(new THREE.Vector3(20, 24, 26));
      camera.zoom = Math.max(camera.zoom, 1.4); camera.updateProjectionMatrix(); controls.update();
    }
    needsFrame = true;
    if (!focus) window.dispatchEvent(new CustomEvent('swarm-select-member', { detail: { id } }));
    if (!active) renderOnce();
  }
  function syncState(next) {
    if (!next || !Array.isArray(next.members)) return;
    if (liveAudit) liveAudit.beforeSync();
    const initial = !membersInitialized;
    const recruits = [];
    board = next;
    const seen = new Set();
    for (const member of next.members) {
      if (member.id === undefined || member.id === null) continue;
      if (!isEmployed(member)) continue;
      const id = String(member.id); if (seen.has(id)) continue; seen.add(id);
      let actor = actors.get(id), returning = false;
      if (!actor && departingActors.has(id)) {
        actor = departingActors.get(id); departingActors.delete(id); actors.set(id, actor); returning = true;
        actor.lifecycle = null; actor.label.dataset.lifecycle = ''; actor.route = [];
      }
      const newlyHired = !actor || returning;
      if (member.isRoot && !actor?.member.isRoot && selectedId === id) selectedId = null;
      if (actor && (actor.member.role !== member.role || !!actor.member.isRoot !== !!member.isRoot)) { disposeActor(actor); actors.delete(id); actor = null; }
      if (!actor) { actor = makeActor(member); actors.set(id, actor); }
      if (newlyHired && !initial && !member.isRoot) recruits.push(actor);
      if (actor.member.status !== member.status) actor.changedAt = elapsed;
      actor.member = member;
      const fullName = window.displayMemberName(member);
      actor.shortName = shortName(fullName);
      // updateLabels owns the displayed text during telemetry refreshes.
      actor.detail.textContent = '';
      actor.detail.setAttribute('aria-hidden', 'true');
      actor.label.dataset.status = member.status || '';
      actor.label.dataset.fullName = fullName;
      actor.label.removeAttribute('title');
      const labelStatus = `${fullName}，${statusNames[member.status] || '状态未知'}`;
      actor.label.setAttribute('aria-label', member.isRoot ? labelStatus : labelStatus + '，点击查看详情');
      actor.ring.material.color.setHex(colorByStatus[member.status] || 0x9eafbd);
      actor.alert.visible = false; // the error state is shown by the DOM bubble in updateLabels
      actor.cup.visible = false;
      actor.select.visible = selectedId === id;
    }
    for (const [id, actor] of actors) if (!seen.has(id)) {
      if (actor.member.isRoot) { disposeActor(actor); actors.delete(id); }
      else beginDeparture(actor);
      if (selectedId === id) selectedId = null;
    }
    reservePersonalMembers();
    for (const actor of actors.values()) {
      const station = actor.member.isRoot ? (rootIdle(actor.member) ? rootRest : rootDesk) : actor.homeStation;
      const target = station.target;
      if (actor.target.distanceTo(target) > .05 || actor.room === null) {
        if (actor.room === null || reduced) { actor.group.position.copy(target); actor.route = []; }
        else {
          const direct = actor.member.isRoot && !actor.delivery ? controlTransitionRoute(officePlan, actor.group.position, target) : null;
          actor.route = direct ? direct.map(point => new THREE.Vector3(point.x, .09, point.z)) : routeToStation(actor, target, station.kind);
        }
        actor.target.copy(target);
      }
      actor.room = roomFor(actor.member); actor.slotKind = station.kind;
      actor.group.scale.setScalar(station.scale);
      if (reduced || paused) animateActor(actor, 0);
    }

    for (const actor of recruits) beginArrival(actor);
    if (reduced) finishReducedEmployment();
    if (next.runId || next.updatedAt || next.members.length) membersInitialized = true;
    updateRoomCounts();
    stage.dataset.agentCount = String(actors.size);
    empty.style.display = actors.size || departingActors.size ? 'none' : '';
    say('拖动平移 · 滚轮缩放 · 点击成员查看会话');
    ingestSubmissions(next.posts);
    if (liveAudit) liveAudit.sync();
    rebuildEdges(); needsFrame = true; if (!active || paused) renderOnce();
  }
  function rebuildEdges() {
    for (const child of [...edgeGroup.children]) { edgeGroup.remove(child); child.geometry.dispose(); child.material.dispose(); }
    const linkKeys = new Set();
    for (const edge of board.edges || []) {
      const source = String(edge.source), target = String(edge.target);
      if (source === target || !actors.has(source) || !actors.has(target)) continue;
      const key = `${source}>${target}:${edge.kind || ''}`; if (linkKeys.has(key)) continue; linkKeys.add(key);
      const geometry = new THREE.BufferGeometry(); geometry.setAttribute('position', new THREE.BufferAttribute(new Float32Array(27), 3));
      const line = new THREE.Line(geometry, new THREE.LineBasicMaterial({ color: edge.kind === 'message' ? 0xd9ba7b : 0x82c5c2, transparent: true, opacity: .42, depthWrite: false }));
      line.userData = { source, target }; line.frustumCulled = false; edgeGroup.add(line);
    }
    updateEdges();
  }
  function updateEdges() {
    edgeGroup.visible = !!document.getElementById('officeLinks')?.checked;
    if (!edgeGroup.visible) return;
    for (const line of edgeGroup.children) {
      const a = actors.get(line.userData.source), b = actors.get(line.userData.target); if (!a || !b) continue;
      const p = line.geometry.attributes.position;
      for (let i = 0; i <= 8; i++) { const t = i / 8; p.setXYZ(i, THREE.MathUtils.lerp(a.group.position.x, b.group.position.x, t), 1.8 + Math.sin(t * Math.PI) * 1.4, THREE.MathUtils.lerp(a.group.position.z, b.group.position.z, t)); }
      p.needsUpdate = true;
    }
  }
  function animateActor(actor, dt, sender) {
    actor.sleepBlend ??= 0;
    if (actor.member.isRoot) {
      updateTelevision();
      if (proofSheet && actor.member.status === 'working' && !paused && !reduced)
        proofSheet.position.x = officePlan.rooms[0].x - 4.04 + (elapsed * .70 % 3.15);
    }
    const delivery = actor.delivery;
    const delivering = !!actor.lifecycle || !!delivery && delivery.phase !== 'settling';
    const route = delivery ? delivery.route : actor.route;
    const moving = route.length > 0 && !sender;
    const exchanging = delivering || !!sender;
    const besideExecutiveDesk = actor.member.isRoot && insideCoordination(actor.group.position)
      && Math.abs(actor.group.position.z - rootDesk.target.z) < .12
      && actor.group.position.x < rootDesk.target.x + 2;
    const nearExecutiveChair = besideExecutiveDesk || (actor.member.isRoot && actor.group.position.distanceTo(rootRest.target) < .9);
    const t = elapsed + actor.seed % 100;
    const status = actor.member.status;
    if (moving && !reduced && !paused && actor.seated < .06 && actor.sleepBlend < .06) {
      const waypoint = route[0];
      const delta = waypoint.clone().sub(actor.group.position);
      const distance = delta.length();
      if (distance < dt * 2.6 + .025) { actor.group.position.copy(waypoint); route.shift(); }
      else { actor.group.position.addScaledVector(delta, dt * 2.6 / distance); actor.group.rotation.y = Math.atan2(-delta.x, -delta.z); }
    } else {
      const partner = delivery?.phase === 'handoff' ? actors.get(delivery.recipient) : sender;
      const position = partner?.group.position;
      const facing = position ? Math.atan2(actor.group.position.x - position.x, actor.group.position.z - position.z) : 0;
      actor.group.rotation.y = reduced || paused ? facing : THREE.MathUtils.lerp(actor.group.rotation.y, facing, Math.min(1, dt * 8));
    }
    actor.body.position.y = 0; actor.body.rotation.set(0, 0, 0); actor.head.rotation.set(0, 0, 0);
    actor.arms.forEach(a => a.rotation.set(0, 0, 0)); actor.elbows.forEach(a => a.rotation.set(0, 0, 0));
    actor.legs.forEach(l => l.rotation.set(0, 0, 0)); actor.knees.forEach(l => l.rotation.set(0, 0, 0));
    const tvRest = rootIdle(actor.member) && actor.slotKind === 'tv';
    const relaxing = tvRest;
    const sleeping = !moving && !exchanging && !actor.coffee && actor.slotKind === 'desk' && isDormant(actor.member);
    const sitting = !moving && !exchanging && !sleeping && actor.slotKind !== 'queue' && (['working', 'waiting'].includes(status) || relaxing);
    const drinking = false;
    actor.cup.visible = drinking;
    actor.seated = reduced || paused ? Number(sitting) : THREE.MathUtils.damp(actor.seated, Number(sitting), 12, dt);
    const seat = actor.seated;
    actor.body.position.y = -.03 * seat + (moving && nearExecutiveChair && seat < .06 ? .07 : 0);
    actor.legs.forEach(l => { l.rotation.x = Math.PI / 2 * seat; });
    actor.knees.forEach(l => { l.rotation.x = -Math.PI / 2 * seat; });
    actor.shins.forEach(l => { l.position.y = -.09 - .11 * seat; l.scale.y = .2 + .22 * seat; });
    actor.feet.forEach(l => { l.position.y = -.2 - .22 * seat; });
    if (sitting || seat > .01) {
      actor.arms.forEach(a => { a.rotation.x = (relaxing ? .2 : 1.15) * seat; });
      actor.elbows.forEach(a => { a.rotation.x = (relaxing ? 1 : .4) * seat; });
      actor.head.rotation.x = (relaxing ? 0 : -.07) * seat;
      actor.body.rotation.x = (relaxing ? 0 : -.03) * seat;
    }
    if (drinking) {
      const sip = reduced || paused ? 0 : Math.pow(.5 + .5 * Math.sin(t * .65), 6);
      actor.arms[1].rotation.x = .4 + sip * .6;
      actor.elbows[1].rotation.x = 1.25 + sip * .65;
      actor.cup.rotation.x = -actor.arms[1].rotation.x - actor.elbows[1].rotation.x;
    }
    actor.sleepBlend = reduced || paused ? Number(sleeping) : THREE.MathUtils.damp(actor.sleepBlend, Number(sleeping), 9, dt);
    const sleep = actor.sleepBlend;
    // Lean forward around the hip (not the floor origin) so the torso never sinks into the chair or desk edge.
    const lean = .84 * sleep;
    actor.body.rotation.x = -lean;
    actor.head.rotation.x = -.1 * sleep; actor.head.rotation.z = .3 * sleep * (actor.seed % 2 ? 1 : -1);
    actor.body.position.x = 0;
    actor.body.position.y = actor.body.position.y * (1 - sleep) + (.5 * (1 - Math.cos(lean)) + .03 * sleep);
    actor.body.position.z = .5 * Math.sin(lean) + .1 * sleep;
    actor.legs.forEach(l => { l.rotation.x = THREE.MathUtils.lerp(l.rotation.x, Math.PI / 2, sleep); }); actor.knees.forEach(l => { l.rotation.x = THREE.MathUtils.lerp(l.rotation.x, -Math.PI / 2, sleep); });
    if (sleep > .01) {
      actor.arms.forEach(a => { a.rotation.x = THREE.MathUtils.lerp(a.rotation.x, 2.41, sleep); });
      actor.elbows.forEach(a => { a.rotation.x = THREE.MathUtils.lerp(a.rotation.x, .12, sleep); });
      actor.shins.forEach(l => { l.position.y = -.2; l.scale.y = .42; }); actor.feet.forEach(l => { l.position.y = -.42; });
      if (!reduced && !paused) actor.body.position.y += Math.sin(t * 1.4) * .008 * sleep;
      actor.cup.visible = false;
    }
    actor.isSleeping = sleeping && sleep > .92 && actor.group.position.distanceTo(actor.target) < .05;
    actor.isWaiting = !actor.member.isRoot && status === 'waiting' && sitting && seat > .92 && actor.group.position.distanceTo(actor.target) < .05;
    actor.isDrinkingCoffee = drinking;
    actor.isCalling = false;
    actor.phone.visible = !!actor.isCalling;
    if (actor.isCalling) { actor.arms[1].rotation.x = .3; actor.elbows[1].rotation.x = 2.1; }
    actor.isWatchingTV = tvRest && sitting && seat > .92 && actor.group.position.distanceTo(actor.target) < .05 && Math.abs(Math.atan2(Math.sin(actor.group.rotation.y), Math.cos(actor.group.rotation.y))) < .08;
    actor.document.visible = !!delivery && actor.seated < .2 && actor.sleepBlend < .2 && ['outbound', 'handoff'].includes(delivery.phase);
    if (delivering && actor.seated < .2) {
      actor.cup.visible = false;
      const handing = delivery?.phase === 'handoff';
      actor.arms[0].rotation.x = handing ? .95 : .35;
      actor.elbows[0].rotation.x = handing ? .55 : 1.15;
      actor.document.rotation.x = -actor.arms[0].rotation.x - actor.elbows[0].rotation.x;
    }
    if (reduced || paused || actor.isSleeping || (status === 'stopped' && !exchanging)) return;
    if (moving) {
      // A short stand-up transition completes before the walking pose takes over.
      const stride = 1 - seat;
      actor.legs[0].rotation.x += Math.sin(t * 9) * .35 * stride; actor.legs[1].rotation.x -= Math.sin(t * 9) * .35 * stride;
      if (!delivering) actor.arms[0].rotation.x -= Math.sin(t * 9) * .22 * stride;
      actor.arms[1].rotation.x += Math.sin(t * 9) * .22 * stride;
      actor.body.position.y += Math.abs(Math.sin(t * 9)) * .025 * stride;
    } else if (status === 'working' && !exchanging && actor.slotKind !== 'queue') {
      actor.elbows[0].rotation.x += Math.sin(t * 12) * .035; actor.elbows[1].rotation.x += Math.sin(t * 12 + Math.PI) * .035;
    } else if (status === 'error' && !exchanging) {
      actor.arms[0].rotation.z = .22; actor.arms[1].rotation.z = -.22; actor.head.rotation.z = Math.sin(t * 1.8) * .08;
    }
  }

  function updateLabels() {
    const occupied = [];
    const priority = actor => Number(actor.id === hoveredId) * 3 + Number(actor.id === selectedId) * 2;
    const sorted = [...actors.values(), ...departingActors.values()].sort((a, b) => priority(b) - priority(a) || a.id.localeCompare(b.id));
    taskTooltip.hidden = true;
    for (const actor of sorted) {
      const sleepLabel = sleepLabels.get(actor.id);
      if (sleepLabel) {
        sleepLabel.hidden = true;
        if (actor.isSleeping && actor.id !== hoveredId && actor.id !== selectedId) {
          actor.head.getWorldPosition(projected); projected.y += .6 * actor.group.scale.x; projected.project(camera);
          const sx = (projected.x * .5 + .5) * width, sy = (-projected.y * .5 + .5) * height;
          if (projected.z >= -1 && projected.z <= 1 && sx > 12 && sx < width - 12 && sy > 20 && sy < height) {
            sleepLabel.hidden = false; sleepLabel.style.left = `${Math.round(sx)}px`; sleepLabel.style.top = `${Math.round(sy - 4)}px`;
          }
        }
      }
      const waitLabel = waitLabels.get(actor.id);
      if (waitLabel) {
        waitLabel.hidden = true;
        if (actor.isWaiting && actor.id !== hoveredId && actor.id !== selectedId) {
          actor.head.getWorldPosition(projected); projected.y += .6 * actor.group.scale.x; projected.project(camera);
          const sx = (projected.x * .5 + .5) * width, sy = (-projected.y * .5 + .5) * height;
          if (projected.z >= -1 && projected.z <= 1 && sx > 12 && sx < width - 12 && sy > 20 && sy < height) {
            waitLabel.hidden = false; waitLabel.style.left = `${Math.round(sx)}px`; waitLabel.style.top = `${Math.round(sy - 4)}px`;
          }
        }
      }
      const alertLabel = alertLabels.get(actor.id);
      if (alertLabel) {
        alertLabel.hidden = true;
        if (actor.member.status === 'error' && !actor.lifecycle && actor.id !== hoveredId && actor.id !== selectedId) {
          actor.head.getWorldPosition(projected); projected.y += .6 * actor.group.scale.x; projected.project(camera);
          const sx = (projected.x * .5 + .5) * width, sy = (-projected.y * .5 + .5) * height;
          if (projected.z >= -1 && projected.z <= 1 && sx > 12 && sx < width - 12 && sy > 20 && sy < height) {
            alertLabel.hidden = false; alertLabel.style.left = `${Math.round(sx)}px`; alertLabel.style.top = `${Math.round(sy - 4)}px`;
          }
        }
      }
      const focused = actor.id === hoveredId || actor.id === selectedId;
      const busy = !actor.lifecycle && actor.member.status === 'working';
      const labelText = actor.lifecycle === 'arriving' ? '入职中' : actor.lifecycle === 'leaving' ? '离职中' : actor.shortName;
      if (actor.name.textContent !== labelText) actor.name.textContent = labelText;
      actor.label.dataset.busy = String(busy);
      if (!busy && !focused && !actor.lifecycle) { actor.label.style.display = 'none'; continue; }
      // Anchor to the actual head, including seated pose. Never stack labels upward.
      actor.head.getWorldPosition(projected); projected.y += .46 * actor.group.scale.x;
      projected.project(camera);
      const x = (projected.x * .5 + .5) * width, anchorY = (-projected.y * .5 + .5) * height;
      const visible = projected.z >= -1 && projected.z <= 1 && x >= 0 && x <= width && anchorY > 0 && anchorY < height;
      actor.label.style.display = visible ? '' : 'none'; if (!visible) continue;
      // Measure the role label before hiding any overlaps.
      const labelWidth = actor.label.offsetWidth || 82;
      const labelHeight = actor.label.offsetHeight || 25;
      const left = Math.max(labelWidth / 2 + 3, Math.min(width - labelWidth / 2 - 3, x));
      const y = anchorY - 8;
      const crowded = occupied.some(r => Math.abs(r.x - left) < (r.w + labelWidth) / 2 + 3 && Math.abs(r.y - y) < Math.max(r.h, labelHeight) + 4);
      if (crowded || y - labelHeight < 3 || y > height - 3) { actor.label.style.visibility = 'hidden'; continue; }
      actor.label.style.visibility = 'visible';
      occupied.push({x:left, y, w:labelWidth, h:labelHeight});
      // Ignore subpixel pose noise while keeping movement/camera tracking continuous.
      const previous = actor.labelScreen;
      if (!previous || Math.abs(previous.x - left) > .6 || Math.abs(previous.y - y) > .6) actor.labelScreen = { x: left, y };
      actor.label.style.left = `${actor.labelScreen.x.toFixed(2)}px`;
      actor.label.style.top = `${actor.labelScreen.y.toFixed(2)}px`;
      actor.label.dataset.anchorY = anchorY.toFixed(2);
      actor.label.dataset.offsetY = (actor.labelScreen.y - anchorY).toFixed(2);
      actor.label.style.zIndex = actor.id === selectedId ? '6' : actor.id === hoveredId ? '5' : '2';
      actor.label.classList.toggle('hovered', actor.id === hoveredId);
      if (actor.id === hoveredId) {
        tooltipName.textContent = `${actor.label.dataset.fullName} · ${busy ? '繁忙中' : statusNames[actor.member.status] || '状态未知'}`;
        const task = actor.member.brief || actor.member.currentTask || '暂未提供任务说明';
        tooltipTask.textContent = String(task).slice(0, 180) + (String(task).length > 180 ? '…' : '');
        taskTooltip.hidden = false;
        const nameRect = actor.label.getBoundingClientRect();
        const available = nameRect.top - 16;
        // Keep the whole card above the name; never flip it onto the character.
        taskTooltip.style.maxHeight = `${Math.max(0, available)}px`;
        const half = taskTooltip.offsetWidth / 2;
        taskTooltip.style.left = `${Math.max(half + 8, Math.min(window.innerWidth - half - 8, nameRect.left + nameRect.width / 2))}px`;
        taskTooltip.style.top = `${Math.max(8, nameRect.top - taskTooltip.offsetHeight - 8)}px`;
        if (available < 48) taskTooltip.hidden = true;
      }
    }
  }
  // Strictly opt-in, read-only measurements of real actor and DOM frames.
  const auditParams = new URLSearchParams(location.search);
  const liveAudit = auditParams.get('audit') === '1' ? (() => {
    const excluded = new Set((auditParams.get('exclude') || '').split(',').filter(Boolean));
    const records = new Map(), details = [];
    const report = { version: 2, startedAt: new Date().toISOString(), frames: 0, syncs: 0,
      excluded: [...excluded], root: { tvFrames: 0, tvVisits: 0 }, participants: {}, nonparticipants: {},
      meetingFrames: 0, meetingVisits: 0, deliveryFrames: 0, completedDeliveries: 0,
      labels: { stableSamples: 0, sizeChanges: 0, anchorChanges: 0, wrongNameSamples: 0, syncNameFlashes: 0 }, details };
    let lastCamera = null, lastFlush = -Infinity;
    let beforeNames = new Map();
    const xyz = v => [v.x, v.y, v.z];
    const difference = (a, b, epsilon = .0001) => a.some((v, i) => Math.abs(v - b[i]) > epsilon);
    const anomaly = (kind, id, data = {}) => { if (details.length < 40) details.push({ frame: report.frames, kind, id, ...data }); };
    const actorRecord = a => {
      if (!records.has(a.id)) records.set(a.id, { sleepAt: null, baseline: null, previous: null, tv: false, stableFrames: 0 });
      return records.get(a.id);
    };
    const inspectNames = phase => {
      for (const a of actors.values()) {
        if (a.lifecycle || a.member.status !== 'working' || a.id === hoveredId || a.id === selectedId || !a.name.textContent || a.label.style.display === 'none' || a.label.style.visibility === 'hidden') continue;
        if (a.name.textContent !== a.shortName && (phase !== 'sync' || a.name.textContent !== beforeNames.get(a.id))) {
          report.labels[phase === 'sync' ? 'syncNameFlashes' : 'wrongNameSamples']++;
          anomaly('wrong-busy-name', a.id, { phase, text: a.name.textContent });
        }
      }
    };
    return {
      beforeSync() { beforeNames = new Map([...actors.values()].map(a => [a.id, a.name.textContent])); },
      sync() { report.syncs++; inspectNames('sync'); },
      sample(now) {
        report.frames++;
        const corners = [];
        for (const x of [grid.west, grid.east]) for (const y of [-.9, 3.1]) for (const z of [grid.currentTop, grid.bottom]) {
          const corner = new THREE.Vector3(x, y, z).project(camera);
          corners.push([corner.x, corner.y]);
        }
        report.camera = { target: xyz(controls.target), zoom: camera.zoom, overview, viewport: [width, height], corners };
        const cameraNow = [...camera.matrixWorld.elements, ...camera.projectionMatrix.elements, width, height];
        const cameraStable = lastCamera && !difference(cameraNow, lastCamera, .00001); lastCamera = cameraNow;
        for (const a of actors.values()) {
          const r = actorRecord(a), position = xyz(a.group.position), target = xyz(a.target), scale = xyz(a.group.scale);
          const moving = !!(a.route?.length || a.delivery || a.coffee);
          const pose = [a.seated || 0, a.sleepBlend || 0, ...xyz(a.group.rotation)];
          const rect = a.label.getBoundingClientRect(), visible = a.label.style.display !== 'none' && a.label.style.visibility !== 'hidden' && rect.width > 0;
          const current = { position, target, scale, pose, name: a.name.textContent, width: rect.width, height: rect.height,
            left: parseFloat(a.label.style.left), top: parseFloat(a.label.style.top), visible };
          if (a.member.isRoot || excluded.has(a.id)) {
            a.head.getWorldPosition(projected).project(camera);
            current.screen = [(projected.x + 1) * width / 2, (1 - projected.y) * height / 2];
          }
          if (a.member.isRoot) {
            report.root.screen = current.screen;
            Object.assign(report.root, { position, target, slotKind: a.slotKind, route: (a.delivery?.route || a.route).map(xyz), id: a.id, room: a.room, status: a.member.status, isWatchingTV: !!a.isWatchingTV, isSleeping: !!a.isSleeping, isCalling: !!a.isCalling, delivery: a.delivery?.phase || null, carryingDocument: !!a.document.visible, insideBoss: insideCoordination(a.group.position) });
            if (a.isWatchingTV) { report.root.tvFrames++; if (!r.tv) report.root.tvVisits++; } r.tv = !!a.isWatchingTV;
          } else if (excluded.has(a.id)) {
            const item = report.participants[a.id] ||= { workingSeen: false, workingFrames: 0, sleepingSeen: false, sleepBeforeWorking: false };
            item.screen = current.screen;
            if (a.isSleeping && !item.workingSeen) item.sleepBeforeWorking = true;
            if (a.member.status === 'working') { item.workingSeen = true; item.workingFrames++; }
            if (a.isSleeping) item.sleepingSeen = true;
            Object.assign(item, { status: a.member.status, room: a.room, isSleeping: !!a.isSleeping, delivery: a.delivery?.phase || null, meeting: null, lifecycle: a.lifecycle || null });
          } else {
            const item = report.nonparticipants[a.id] ||= { armed: false, awakeFramesAfterSleep: 0, targetChanges: 0, scaleChanges: 0, positionChanges: 0 };
            if (!r.baseline) {
              if (a.isSleeping && !moving) { r.sleepAt ??= now; if (now - r.sleepAt >= 1000) { r.baseline = current; item.armed = true; } }
              else r.sleepAt = null;
            } else {
              if (!a.isSleeping) { item.awakeFramesAfterSleep++; if (r.previous?.sleeping !== false) anomaly('nonparticipant-awake', a.id); }
              for (const field of ['target', 'scale', 'position']) if (difference(current[field], r.baseline[field], .001) && (!r.previous || difference(current[field], r.previous[field], .001))) {
                item[field + 'Changes']++; anomaly('nonparticipant-' + field, a.id, { initial: r.baseline[field], actual: current[field] });
              }
            }
            Object.assign(item, { status: a.member.status, isSleeping: !!a.isSleeping });
          }
          if (a.delivery) report.deliveryFrames++;
          const flow = report.flow ||= { phoneFrames: 0, pickupFrames: 0, coffeeFrames: 0, deskSleepFrames: 0, rootOutsideCommandFrames: 0, pickupOutsideCommandFrames: 0, waitingFrames: 0, rootDirectHandoffFrames: 0, rootReturnFrames: 0, rootCarryingFrames: 0 };
          if (a.isCalling) flow.phoneFrames++;
          if (a.isWaiting) flow.waitingFrames++;
          if (a.member.isRoot && a.delivery?.phase === 'handoff') flow.rootDirectHandoffFrames++;
          if (a.member.isRoot && ['return', 'settling'].includes(a.delivery?.phase)) flow.rootReturnFrames++;
          if (a.member.isRoot && a.document.visible) flow.rootCarryingFrames++;
          if (a.isDrinkingCoffee) flow.coffeeFrames++;
          if (!a.member.isRoot && a.isSleeping && a.slotKind === 'desk') flow.deskSleepFrames++;
          if (a.member.isRoot && !insideCoordination(a.group.position)) flow.rootOutsideCommandFrames++;
          const item = report.participants[a.id];
          if (item) Object.assign(item, { slotKind: a.slotKind, target, position, isWaiting: !!a.isWaiting, physicalRoom: Object.keys(rooms).find(key => { const r = rooms[key]; return a.group.position.x > r.x-r.w/2 && a.group.position.x < r.x+r.w/2 && a.group.position.z > r.z-r.d/2 && a.group.position.z < r.z+r.d/2; }) || 'corridor', isCalling: !!a.isCalling, coffee: a.coffee?.phase || null, isDrinkingCoffee: !!a.isDrinkingCoffee });
          const stable = r.previous && cameraStable && !moving && !difference(position, r.previous.position, .0001) && !difference(scale, r.previous.scale) && !difference(pose, r.previous.pose, .0001);
          r.stableFrames = stable ? r.stableFrames + 1 : 0;
          if (r.stableFrames >= 5 && current.visible && r.previous.visible && current.name === r.previous.name && a.member.status === 'working') {
            report.labels.stableSamples++;
            if (Math.abs(rect.width - r.previous.width) > .1 || Math.abs(rect.height - r.previous.height) > .1) { report.labels.sizeChanges++; anomaly('stable-label-size', a.id); }
            if (Math.abs(current.left - r.previous.left) > .7 || Math.abs(current.top - r.previous.top) > .7) { report.labels.anchorChanges++; anomaly('stable-label-anchor', a.id, { before: [r.previous.left, r.previous.top], after: [current.left, current.top] }); }
          }
          r.previous = { ...current, sleeping: !!a.isSleeping };
        }
        inspectNames('frame'); report.completedDeliveries = completedDeliveries;
        report.phoneCount = Number(stage.dataset.phoneCount || 0); report.pickupCount = Number(stage.dataset.pickupCount || 0); report.coffeeCount = Number(stage.dataset.coffeeCount || 0);
        report.reviewMeetingCount = 0;
        report.rootHandoffCount = Number(stage.dataset.rootHandoffCount || 0); report.rootReturnCount = Number(stage.dataset.rootReturnCount || 0); report.lastRootHandoff = stage.dataset.lastRootHandoff; report.lastRootReturn = stage.dataset.lastRootReturn;
        report.lastPhone = stage.dataset.lastPhone; report.lastPickup = stage.dataset.lastPickup; report.lastCoffee = stage.dataset.lastCoffee;
        report.lastDelivery = stage.dataset.lastDelivery; report.activeMeeting = null; report.recruitmentCount = Number(stage.dataset.recruitmentCount); report.departureCount = Number(stage.dataset.departureCount); report.arriving = [...actors.values()].filter(a => a.lifecycle === 'arriving').map(a => a.id); report.leaving = [...departingActors.keys()]; report.rooms = officePlan?.rooms.length || 0; report.deskHandoffCount = Number(stage.dataset.deskHandoffCount || 0);
        // A paused scene only renders on demand. Publish that frame before rendering stops.
        if (paused || now - lastFlush >= 500) {
          report.paused = paused;
          report.updatedAt = new Date().toISOString();
          stage.dataset.liveAudit = JSON.stringify(report);
          lastFlush = now;
        }
      }
    };
  })() : null;

  let renderCount = 0;
  const updateAnimationState = () => { stage.dataset.animationState = contextLost ? 'context-lost' : !active || document.hidden ? 'hidden' : paused ? 'paused' : reduced ? 'reduced-motion' : 'running'; };
  function renderOnce() {
    if (contextLost) return;
    controls.update(); updateEdges(); updateEmploymentDisplay();
    const transfer = document.getElementById('officeTransfer');
    const inTransit = [...actors.values()].filter(a => a.delivery && a.delivery.phase !== 'settling').length;
    const transferText = inTransit ? `${inTransit} 位成员正在交接内容` : '';
    if (transfer && transfer.textContent !== transferText) transfer.textContent = transferText;
    renderer.render(scene, camera); updateLabels(); needsFrame = false;
    stage.dataset.renderCount = String(++renderCount);
    if (liveAudit) liveAudit.sample(performance.now());
  }
  function frame(now) {
    raf = 0;
    active = officeIsVisible();
    if (!active || contextLost) { taskTooltip.hidden = true; updateAnimationState(); return; }
    raf = requestAnimationFrame(frame);
    if (now - lastFrame < 1000 / 30) return;
    if ((paused || reduced) && !needsFrame) { controls.update(); return; }
    const dt = Math.max(0, Math.min((now - lastTime) / 1000, .5)); lastTime = now; lastFrame = now;
    if (!paused) {
      // Slow renderers still advance real-time arrivals and handoffs. Small
      // movement steps preserve aisle turns and pose transitions between frames.
      const steps = Math.max(1, Math.ceil(dt / .07)), step = dt / steps;
      const receivers = new Map();
      for (let i = 0; i < steps; i++) {
        elapsed += step;
        receivers.clear();
        for (const actor of actors.values()) {
          cancelLegacyCoffee(actor);
          if (!actor.lifecycle) updateDelivery(actor, step);
          if (actor.delivery?.phase === 'handoff') receivers.set(actor.delivery.recipient, actor);
        }
        for (const actor of actors.values()) animateActor(actor, step, receivers.get(actor.id));
        for (const actor of departingActors.values()) animateActor(actor, step);
        advanceEmployment();
      }
    }
    renderOnce();
  }
  function resume() {
    active = officeIsVisible();
    updateAnimationState();
    if (!raf && active && !contextLost && !document.hidden) { lastTime = performance.now(); raf = requestAnimationFrame(frame); }
  }
  function stop() { if (raf) cancelAnimationFrame(raf); raf = 0; taskTooltip.hidden = true; updateAnimationState(); }
  function resize() {
    const rect = stage.getBoundingClientRect(); if (!rect.width || !rect.height) return;
    width = rect.width; height = rect.height;
    renderer.setSize(width, height, false);
    const aspect = width / height;
    // Fit the actual rotated footprint, including narrow portrait panels.
    const view = camera.matrixWorld.elements, depth = grid.bottom - grid.currentTop + grid.edge * 2;
    const projectedW = Math.abs(view[0]) * floorWidth + Math.abs(view[2]) * depth;
    const projectedH = Math.abs(view[4]) * floorWidth + Math.abs(view[6]) * depth + Math.abs(view[5]) * 4;
    const usableW = Math.max(.6, 1 - 24 / width), usableH = Math.max(.6, 1 - 48 / height);
    const halfHeight = overview ? Math.max(4, projectedH / (2 * usableH), projectedW / (2 * aspect * usableW)) : camera.top;
    camera.left = -halfHeight * aspect; camera.right = halfHeight * aspect; camera.top = halfHeight; camera.bottom = -halfHeight;
    camera.updateProjectionMatrix(); needsFrame = true; if (active && !contextLost) renderOnce();
  }
  function pick(event) {
    const rect = renderer.domElement.getBoundingClientRect();
    pointer.set((event.clientX - rect.left) / rect.width * 2 - 1, -(event.clientY - rect.top) / rect.height * 2 + 1);
    raycaster.setFromCamera(pointer, camera);
    return raycaster.intersectObjects(actorGroup.children, true).find(hit => hit.object.userData.memberId)?.object.userData.memberId || null;
  }
  const fingers = new Set();
  let press = null;
  stage.addEventListener('pointerdown', e => {
    fingers.add(e.pointerId);
    press = fingers.size === 1 ? { x: e.clientX, y: e.clientY, button: e.button, label: e.target.closest('.office-person-label')?.dataset.memberId, dragged: false } : null;
    if (fingers.size > 1) overview = false;
  }, true);
  stage.addEventListener('pointermove', e => {
    if (press && fingers.has(e.pointerId) && Math.hypot(e.clientX - press.x, e.clientY - press.y) >= 6) {
      press.dragged = true;
      overview = false;
    }
    hoveredId = press?.dragged || fingers.size > 1 ? null : e.target.closest('.office-person-label')?.dataset.memberId || pick(e);
    renderer.domElement.style.cursor = press?.dragged ? 'grabbing' : hoveredId && !actors.get(hoveredId)?.member.isRoot ? 'pointer' : 'grab';
    needsFrame = true;
  }, true);
  stage.addEventListener('pointerup', e => {
    if (fingers.delete(e.pointerId) && press?.button === 0 && !press.dragged && Math.hypot(e.clientX - press.x, e.clientY - press.y) < 6) {
      const id = press.label || pick(e);
      if (id) selectMember(id, false); else deselectMember();
    }
    press = null;
  }, true);
  stage.addEventListener('pointercancel', e => { fingers.delete(e.pointerId); press = null; });
  stage.addEventListener('wheel', () => { overview = false; }, { capture: true, passive: true });
  renderer.domElement.addEventListener('pointerleave', () => { hoveredId = null; needsFrame = true; });
  renderer.domElement.addEventListener('webglcontextlost', e => { e.preventDefault(); contextLost = true; stage.dataset.webglState = 'lost'; stop(); say('3D 显示暂时中断，正在等待恢复；成员数据仍保留。'); });
  renderer.domElement.addEventListener('webglcontextrestored', () => { contextLost = false; stage.dataset.webglState = 'ready'; say(`${actors.size} 位真实成员 · 3D 显示已恢复`); resize(); resume(); });
  document.getElementById('officeReset')?.addEventListener('click', home);
  for (const [id, multiplier] of [['officeZoomIn', 1.2], ['officeZoomOut', 1 / 1.2]]) document.getElementById(id)?.addEventListener('click', () => { overview = false; camera.zoom = THREE.MathUtils.clamp(camera.zoom * multiplier, .55, controls.maxZoom); camera.updateProjectionMatrix(); needsFrame = true; if (paused) renderOnce(); });
  document.getElementById('officePause')?.addEventListener('click', event => {
    paused = !paused; event.currentTarget.setAttribute('aria-pressed', String(paused)); event.currentTarget.textContent = paused ? '继续动态' : '暂停动态';
    lastTime = performance.now();
    updateAnimationState();
    say(paused ? '人物动态已暂停，仍可平移、缩放和查看成员。' : `${actors.size} 位真实成员 · 动态已继续`); needsFrame = true;
  });
  document.getElementById('officeLinks')?.addEventListener('change', () => { needsFrame = true; if (paused) renderOnce(); });
  renderer.domElement.addEventListener('keydown', event => {
    if (event.key === 'Home' || event.key === '0') { event.preventDefault(); home(); }
    else if (event.key === '+' || event.key === '=') document.getElementById('officeZoomIn')?.click();
    else if (event.key === '-') document.getElementById('officeZoomOut')?.click();
    else if (event.key === 'Escape') deselectMember();
  });
  // Clicking anywhere outside the stage, name labels or detail card releases the selection.
  document.addEventListener('pointerdown', e => {
    if (selectedId == null) return;
    if (e.target.closest?.('#officeStage, .office-person-label, #officeDetail, #sideMembers, .office-controls, dialog')) return;
    deselectMember();
  });
  function applyTheme() {
    palette = palettes[document.documentElement.dataset.theme] || palettes.dark;
    scene.fog.color.set(getComputedStyle(stage).getPropertyValue('--canvas').trim());
    const night = palette === palettes.dark;
    skylight.intensity = night ? 1.25 : 1.65;
    sun.intensity = night ? 1.15 : 2.55;
    rim.intensity = night ? 1.15 : .7;
    skylight.color.setHex(palette.sky);
    skylight.groundColor.setHex(palette.bounce);
    sun.color.setHex(palette.sun);
    rim.color.setHex(palette.rim);
    fill.color.setHex(palette.fill);
    if (officePlan) buildArchitecture(officePlan);
    needsFrame = true;
    if (officePlan && active) renderOnce();
  }
  applyTheme();
  window.addEventListener('swarm-theme', applyTheme);
  window.addEventListener('swarm-state', event => syncState(event.detail));
  window.addEventListener('swarm-focus', event => { if (event.detail?.id != null) selectMember(String(event.detail.id), true); });
  window.addEventListener('swarm-view', event => { active = !!event.detail?.active && officeIsVisible(); if (active) { resize(); resume(); } else stop(); });
  document.addEventListener('visibilitychange', () => { active = officeIsVisible(); if (active) { resize(); resume(); } else stop(); });
  const reduceChange = event => { reduced = event.matches; if (reduced) for (const actor of actors.values()) { actor.coffee = null; actor.coffeeRequest = null; actor.isDrinkingCoffee = false; actor.cup.visible = false; actor.group.position.copy(actor.target); actor.route = []; updateDelivery(actor, 0); animateActor(actor, 0); } if (reduced) finishReducedEmployment(); updateAnimationState(); needsFrame = true; };
  media.addEventListener('change', reduceChange);
  const hideTooltip = () => { taskTooltip.hidden = true; needsFrame = true; };
  window.addEventListener('scroll', hideTooltip, true);
  const observer = new ResizeObserver(resize); observer.observe(stage);
  // Release GPU allocations if the hosting document is actually discarded.
  window.addEventListener('pagehide', event => {
    if (event.persisted) { stop(); return; }
    stop(); observer.disconnect(); controls.dispose(); media.removeEventListener('change', reduceChange);
    window.removeEventListener('swarm-theme', applyTheme);
    window.removeEventListener('scroll', hideTooltip, true); taskTooltip.remove();
    for (const actor of [...actors.values(), ...departingActors.values()]) disposeActor(actor);
    for (const line of edgeGroup.children) { line.geometry.dispose(); line.material.dispose(); }
    clearArchitecture(); ground.geometry.dispose(); ground.material.dispose();
    for (const material of materials.values()) material.dispose();
    boxGeometry.dispose(); cylinderGeometry.dispose(); renderer.dispose();
  });
  window.addEventListener('pageshow', () => { active = officeIsVisible(); if (active) { resize(); resume(); } else stop(); });
  controls.addEventListener('change', () => { needsFrame = true; });
  syncState(window.swarmBoardState || { members: [], edges: [] }); resize(); resume();
}
