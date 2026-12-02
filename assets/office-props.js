// Cutaway print works. Static architecture is batched after the room plan is built.
export function createProps({ THREE, box, glow, cylinder, boxGeometry, staticGroup, textTextures, layoutMaterials }) {
  const steel = 0x314659, rail = 0x607780, paper = 0xffe8bc, orange = 0xe66d40;
  function roller(group, x, y, z, radius, length, color) {
    const axis = cylinder(group, x, y, z, radius, length, color);
    axis.rotation.z = Math.PI / 2;
    return axis;
  }

  function sign(room, palette) {
    const canvas = document.createElement('canvas');
    const ctx = canvas.getContext('2d');
    const font = size => `500 ${size}px "PingFang SC", "Microsoft YaHei", system-ui, sans-serif`;
    const padding = 25, maxTextWidth = 760, pixelsPerUnit = 144;
    ctx.font = font(104);
    const naturalWidth = ctx.measureText(room.title).width;
    const size = naturalWidth <= maxTextWidth ? 104 : Math.max(72, Math.floor(104 * maxTextWidth / naturalWidth));
    ctx.font = font(size);
    const lines = [''];
    for (const character of room.title) {
      const i = lines.length - 1;
      if (ctx.measureText(lines[i] + character).width <= maxTextWidth) lines[i] += character;
      else if (i === 0) lines.push(character);
      else {
        const tail = Array.from(lines[i]);
        while (ctx.measureText(tail.join('') + '…').width > maxTextWidth) tail.pop();
        lines[i] = tail.join('') + '…';
        break;
      }
    }
    const indexWidth = 107;
    canvas.width = indexWidth + Math.ceil(Math.max(...lines.map(line => ctx.measureText(line).width))) + 2 * padding;
    canvas.height = lines.length === 1 ? 144 : 176;
    ctx.fillStyle = palette.signFace;
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = '#' + room.color.toString(16).padStart(6, '0');
    ctx.fillRect(0, 0, indexWidth, canvas.height);
    ctx.fillStyle = '#203347'; ctx.font = '600 55px monospace'; ctx.textAlign = 'center';
    ctx.fillText(room.isControl ? 'HQ' : String(room.index).padStart(2, '0'), indexWidth / 2, canvas.height / 2 + 19);
    ctx.font = font(size);
    ctx.fillStyle = palette.signInk;
    ctx.textAlign = 'center';
    lines.forEach((line, i) => {
      const ink = ctx.measureText(line);
      const middle = (i + .5) * canvas.height / lines.length;
      ctx.fillText(line, (canvas.width + indexWidth) / 2, middle + (ink.actualBoundingBoxAscent - ink.actualBoundingBoxDescent) / 2);
    });

    // Mipmaps and anisotropic filtering preserve fine strokes on a receding wall.
    const texture = new THREE.CanvasTexture(canvas);
    texture.colorSpace = THREE.SRGBColorSpace;
    texture.minFilter = THREE.LinearMipmapLinearFilter;
    texture.anisotropy = 8;
    textTextures.push(texture);
    const paint = new THREE.MeshBasicMaterial({map: texture, toneMapped: false});
    const edge = new THREE.MeshBasicMaterial({color: palette.signEdge, toneMapped: false});
    layoutMaterials.push(paint, edge);
    const w = canvas.width / pixelsPerUnit, h = canvas.height / pixelsPerUnit;
    // BoxGeometry's +Z face carries the lettering. The other five faces are solid matte paint.
    const plaque = new THREE.Mesh(boxGeometry, [edge, edge, edge, edge, paint, edge]);
    plaque.scale.set(w, h, .19);
    plaque.position.set(room.x, 2.02, room.back + .65);
    plaque.rotation.x = -.22;
    plaque.castShadow = true;
    staticGroup.add(plaque);
  }
  function workshopShell(room, palette) {
    const { x, z, back, w, d } = room, side = Math.sign(x);
    const wall = (dx, y, dz, width, height, depth, color) =>
      box(staticGroup, x + dx, y, back + dz, width, height, depth, color);
    // A brick knee wall, continuous steel lintel and three north-light roof bays.
    wall(0, .57, 0, w, 1.14, .35, palette.brick);
    wall(0, 1.15, 0, w, .12, .42, paper);
    for (let bay = 0; bay < 3; bay++) {
      const width = w / 3, mid = (bay - 1) * width;
      wall(mid, 1.84, -.04, width - .14, 1.34, .14, palette.glass);
      for (const offset of [-.95,.95]) {
        const reflection = wall(mid + offset, 1.86, .045, .15, .98, .022, palette.reflection);
        reflection.rotation.z = -.24;
      }
      wall(mid, 1.83, .075, width, .08, .12, rail);
      wall(mid, 1.82, .065, .09, 1.4, .12, steel);
      wall(mid - width / 2 + .09, 1.38, .035, .17, 2.76, .36, steel);
      // Sloping metal cap and glazed raised end give each bay its sawtooth silhouette.
      const slope = wall(mid, 2.84, .08, width, .15, .92, steel);
      slope.rotation.z = .17;
      wall(mid + width / 2 - .1, 2.81, .04, .14, .65, .55, palette.glass);
    }
    wall(w / 2 - .08, 1.36, 0, .16, 2.72, .39, steel);
    wall(0, 2.52, .10, w + .1, .15, .32, rail);
    // Exposed conduit returns down the outer edge, away from the central aisle.
    const outer = side * (w / 2 - .16);
    wall(outer, .23, d / 2, .22, .46, d, palette.brick);
    wall(outer, .51, d / 2, .28, .09, d, paper);
    for (const fraction of [.13,.55,.95]) wall(outer, .36, d * fraction, .32, .7, .24, steel);
    // Tile joints and the painted safety line are flush with the walkable surface.
    for (let offset = 1.7; offset < d; offset += 1.8)
      wall(0, .073, offset, w - .2, .012, .025, palette.joint);
    for (let dx = -w / 2 + 1.9; dx < w / 2; dx += 1.9)
      wall(dx, .074, d / 2, .025, .012, d, palette.joint);
    wall(-side * (w / 2 - .28), .08, d / 2, .10, .014, d - .4, room.color);
    // Apertures in the cast base make the platform readable from a low angle.
    for (let dx = -4; dx <= 4; dx += 2) {
      box(staticGroup, x + dx, -.52, z + d / 2 + .027, .98, .17, .06, steel, false);
    }
    sign(room, palette);
  }

  function boiler(room) {
    const x = room.x - 4.55, z = room.back + .8;
    box(staticGroup, x, .62, z, 1.45, 1.18, 1.22, steel);
    box(staticGroup, x, 1.26, z, 1.55, .18, 1.28, rail);
    cylinder(staticGroup, x, 2.7, z, .44, 2.85, orange);
    for (const height of [2.2,3.42]) cylinder(staticGroup, x, height, z, .45, .38, paper);
    cylinder(staticGroup, x, 4.22, z, .55, .24, steel);
    cylinder(staticGroup, x, 4.35, z, .34, .035, 0x182638);
    for (let i = 0; i < 3; i++) box(staticGroup, x, .42 + i * .2, z + .63, .93, .09, .05, rail);
    const ductX = x + .99;
    cylinder(staticGroup, ductX, 1.04, z, .14, 1.9, rail);
    roller(staticGroup, x + .54, 1.93, z, .15, 1.15, rail);
  }

  function printingPress(room) {
    const g = new THREE.Group();
    g.position.set(room.x - 4.25, 0, room.back + .95);
    staticGroup.add(g);
    box(g, 0, .18, 0, 1.95, .32, 1.18, steel);
    box(g, 0, .53, -.04, 1.68, .43, 1.03, room.color);
    for (const x of [-.68,.68]) box(g, x, 1.05, -.04, .2, .95, .85, rail);
    if (room.index % 2) {
      roller(g, 0, 1.15, .06, .44, 1.25, paper);
      roller(g, 0, 1.15, .06, .15, 1.98, steel);
      box(g, 0, .79, .46, .90, .05, .52, paper);
    } else {
      box(g, 0, 1.6, -.1, 1.7, .31, .87, room.color);
      box(g, 0, 1.19, -.05, 1.05, .28, .65, steel);
      box(g, 0, .82, .22, 1.16, .12, .75, paper);
      const wheel = cylinder(g, .81, 1.22, .5, .39, .17, orange);
      wheel.rotation.x = Math.PI / 2;
      box(g, .81, 1.22, .60, .12, .48, .08, paper);
    }
  }

  function inkRack(room) {
    const x = room.x + 4.65, z = room.back + .69;
    box(staticGroup, x, .56, z, 1.32, 1.12, .70, steel);
    for (const y of [.18,.68,1.18]) box(staticGroup, x, y, z + .12, 1.43, .1, .92, rail);
    for (let i = 0; i < 3; i++) {
      const px = x - .42 + i * .42;
      cylinder(staticGroup, px, .93, z + .22, .16, .39, [orange,paper,room.color][i]);
      cylinder(staticGroup, px, 1.15, z + .22, .18, .05, steel);
    }
  }

  // Paper runs from the feed tray through the impression cylinder to the delivery pile.
  // The front service strip is beyond every walking route, even as a room gains rows.
  function proofingPress(room) {
    const g = new THREE.Group(); g.position.set(room.x - 2.35, .07, room.back + room.d - .74);
    staticGroup.add(g);
    for (const x of [-1.62,1.65]) box(g, x, .21, 0, .39, .42, .87, steel);
    box(g, 0, .53, 0, 4.1, .32, 1.0, 0x406d73);
    box(g, 0, .71, 0, 3.95, .07, .88, rail);
    for (const x of [-1.25,-.95,-.65,-.35,.65,.95,1.25]) {
      const drum = cylinder(g, x, .77, 0, .108, .90, 0xa0a7a0);
      drum.rotation.x = Math.PI / 2;
    }
    for (const z of [-.41,.41]) {
      box(g, .18, 1.06, z, 1.05, .72, .16, 0x3b7e80);
      box(g, .18, 1.48, z, 1.18, .14, .21, 0x568f8d);
    }
    const drum = cylinder(g, .18, 1.16, 0, .30, 1.24, orange);
    drum.rotation.x = Math.PI / 2;
    const wheel = cylinder(g, .18, 1.16, .68, .36, .12, steel);
    wheel.rotation.x = Math.PI / 2;
    box(g, .18, 1.16, .76, .38, .09, .12, paper);
    box(g, 1.59, .82, 0, .64, .10, .73, paper);
    for (const x of [-1.34,-.26,.80]) box(g, x, .51, .52, .75, .08, .045, 0x94b7a9);
    const sheet = new THREE.Group();
    box(sheet, 0, 0, 0, .66, .028, .69, paper, false);
    [0x509899, 0xd67971, 0xd8ae5e].forEach((ink, i) =>
      box(sheet, -.18 + i * .17, .019, 0, .12, .01, .40, ink, false));
    sheet.position.set(g.position.x - 1.6, .98, g.position.z);
    return sheet;
  }

  function paperStock(room) {
    const g = new THREE.Group();
    const side = Math.sign(room.x);
    g.position.set(room.x + side * 4.08, .08, room.back + room.d - .70);
    staticGroup.add(g);
    for (const x of [-.68,0,.68]) box(g, x, .10, 0, .20, .20, .93, 0x906743);
    box(g, 0, .24, 0, 1.72, .12, .98, 0xc59e68);
    for (let i = 0; i < 3; i++) {
      const y = .4 + .24 * i;
      box(g, i % 2 * .04, y, 0, 1.47, .21, .83, i === 1 ? 0xe3cda6 : paper);
      for (const x of [-.45,.45]) box(g, x, y, 0, .09, .22, .85, room.color);
    }
  }

  function floorMark(room, palette) {
    const canvas = document.createElement('canvas'); canvas.width = 160; canvas.height = 80;
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = palette.floorInk;
    ctx.fillRect(2, 10, 6, 60); ctx.fillRect(152, 10, 6, 60);
    ctx.font = '600 65px monospace'; ctx.textAlign = 'center';
    ctx.fillText(room.isControl ? 'HQ' : String(room.index).padStart(2, '0'), 80, 61);
    const texture = new THREE.CanvasTexture(canvas); texture.colorSpace = THREE.SRGBColorSpace;
    texture.anisotropy = 8; textTextures.push(texture);
    const ink = new THREE.MeshBasicMaterial({ map: texture, transparent: true, opacity: .62, depthWrite: false });
    layoutMaterials.push(ink);
    const decal = new THREE.Mesh(boxGeometry, ink);
    decal.position.set(room.x + (room.isControl ? 3.3 : -Math.sign(room.x) * 3.5), .086, room.back + room.d - .70);
    decal.rotation.x = -Math.PI / 2; decal.scale.set(1.78, .89, .002);
    staticGroup.add(decal);
  }

  function desk(color) {
    const g = new THREE.Group();
    // The CRT, sheet feeder and registration keys face the seated operator (-Z).
    box(g, -.56, .40, 0, .42, .73, .74, steel);
    box(g, .63, .40, 0, .15, .73, .74, rail);
    box(g, 0, .79, 0, 1.7, .17, .95, paper);
    box(g, 0, .73, -.47, 1.7, .11, .06, color);
    box(g, -.16, 1.15, .15, .83, .59, .42, 0xa9b6a6);
    glow(g, -.16, 1.18, -.071, .64, .37, .035, 0x466d70);
    for (let i = 0; i < 2; i++)
      glow(g, -.22 + i * .07, 1.24 - i * .12, -.097, .34 + i * .1, .045, .02, 0xbce2bd);
    box(g, -.13, .90, -.31, .73, .06, .22, steel);
    box(g, .56, .93, .05, .35, .1, .58, color);
    box(g, .55, 1.0, .17, .28, .035, .30, paper);
    box(g, 0, .45, -.86, .65, .17, .58, color);
    box(g, 0, .68, -1.15, .66, .40, .14, steel);
    cylinder(g, 0, .23, -.86, .095, .34, rail);
    box(g, 0, .1, -.86, .69, .10, .24, steel);
    return g;
  }

  function officeChair() {
    const g = new THREE.Group();
    box(g, 0, .44, 0, .85, .18, .75, orange);
    box(g, 0, .78, .35, .86, .60, .16, orange);
    for (const x of [-.3,.3]) box(g, x, .22, 0, .12, .40, .59, steel);
    return g;
  }

  function executiveDesk() {
    const g = new THREE.Group();
    box(g, 0, .50, 0, 2.85, .9, 1.12, steel);
    box(g, 0, 1.02, 0, 3.14, .18, 1.3, paper);
    box(g, -.50, 1.48, .13, 1.22, .74, .53, rail);
    glow(g, -.50, 1.49, -.15, 1.01, .51, .04, 0x406f70);
    for (let i = 0; i < 3; i++)
      glow(g, -.65 + i * .09, 1.59 - i * .10, -.18, .42 + i * .17, .045, .025, 0xbde6bc);
    box(g, -.48, 1.15, -.4, 1.03, .07, .22, steel);
    box(g, .8, 1.21, .01, .79, .20, .73, orange);
    box(g, .80, 1.33, .13, .60, .055, .42, paper);
    for (let i = 0; i < 4; i++) box(g, .46 + i * .21, .56, .58, .09, .45, .05, rail);
    const chair = officeChair(); chair.position.z = -.98; chair.rotation.y = Math.PI; g.add(chair);
    return g;
  }
  return { workshopShell, boiler, printingPress, inkRack, proofingPress, paperStock, floorMark, desk, officeChair, executiveDesk };
}
