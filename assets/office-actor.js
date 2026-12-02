// Builds the voxel person (body, head, limbs, props, rings) for one member.
// DOM labels and behaviour stay in company.js; this module only creates meshes.
export function buildActorModel({ THREE, box, colorByStatus, parent }, member, seed) {
  const role = member.isRoot || member.role === 'coordinator' ? 'coordinator' : member.role || 'worker';
  const jacket = role === 'coordinator' ? 0xc45d40 : role === 'verifier' ? 0xc2a0ad : [0x558b88, 0x60829a, 0x7c927c][seed % 3];
  const skin = [0xf0c8a0, 0xd9a277, 0xb67d5b, 0xe7b990, 0x8e624c][(seed >>> 3) % 5];
  const hair = [0x3c3732, 0x6b4b36, 0xc49b63, 0x283c42, 0x806153][(seed >>> 7) % 5];
  const group = new THREE.Group(); parent.add(group);
  const body = new THREE.Group(); group.add(body);
  box(body, 0, .77, 0, .49, .57, .29, jacket);
  box(body, 0, .75, -.153, .065, .46, .022, 0xdde1cd);
  box(body, 0, .98, -.15, .26, .07, .04, 0xffffff);
  box(body, 0, .7, -.162, .38, .34, .035, 0x374c5b);
  for (const side of [-1, 1]) box(body, side * .14, .91, -.164, .065, .23, .036, 0x374c5b);
  box(body, 0, .5, 0, .51, .07, .31, 0x1a1f2b); box(body, 0, .5, -.16, .08, .06, .02, 0xd9c27a, false);
  box(body, .13, .85, -.165, .12, .17, .015, 0xffffff, false); box(body, .13, .91, -.172, .1, .05, .01, role === 'verifier' ? 0xc2a0ad : 0x45b6ff, false);
  box(body, 0, 1.08, 0, .14, .14, .16, skin);
  const head = new THREE.Group(); head.position.set(0, 1.32, 0); body.add(head);
  box(head, 0, 0, 0, .48, .47, .41, skin);
  box(head, 0, .25, .025, .53, .15, .46, hair);
  box(head, -.23, .09, .08, .08, .29, .35, hair);
  if (seed % 2) box(head, .23, .11, .12, .09, .25, .25, hair);
  box(head, -.255, -.02, 0, .05, .12, .1, skin); box(head, .255, -.02, 0, .05, .12, .1, skin);
  const hairStyle = (seed >>> 11) % 3;
  if (hairStyle === 1) { box(head, 0, -.08, .2, .52, .55, .1, hair); box(head, -.27, -.1, .08, .06, .4, .3, hair); box(head, .27, -.1, .08, .06, .4, .3, hair); }
  else if (hairStyle === 2) { box(head, 0, .4, .02, .22, .16, .22, hair); box(head, 0, .24, .2, .5, .2, .12, hair); }
  else box(head, 0, .12, .22, .5, .38, .06, hair);
  box(head, -.115, .015, -.214, .058, .061, .021, 0x253437, false);
  box(head, .115, .015, -.214, .058, .061, .021, 0x253437, false);
  box(head, 0, -.115, -.216, .12, .027, .02, 0xb66f60, false);
  if (role === 'coordinator') {
    box(head, 0, .36, 0, .55, .12, .47, 0xee9059);
    box(head, 0, .32, -.28, .57, .065, .17, 0xee9059);
  } else if (role === 'verifier') {
    box(head, -.115, .015, -.232, .18, .14, .035, 0x394d52);
    box(head, .115, .015, -.232, .18, .14, .035, 0x394d52);
    box(head, 0, .025, -.233, .09, .025, .034, 0x394d52);
    box(head, -.115, .03, -.253, .11, .075, .018, 0x9dc5b8, false);
    box(head, .115, .03, -.253, .11, .075, .018, 0x9dc5b8, false);
  } else {
    box(head, -.29, .01, 0, .1, .22, .23, 0x374e5b);
    box(head, .29, .01, 0, .1, .22, .23, 0x374e5b);
    box(head, 0, .35, .02, .57, .065, .11, 0x374e5b);
  }
  const elbows = [], knees = [], shins = [], feet = [];
  const arms = [-1, 1].map((side) => {
    const pivot = new THREE.Group(); pivot.position.set(side * .32, .96, 0); body.add(pivot);
    box(pivot, 0, -.12, 0, .18, .26, .24, jacket);
    const elbow = new THREE.Group(); elbow.position.y = -.25; pivot.add(elbow); elbows.push(elbow);
    box(elbow, 0, -.105, 0, .16, .23, .19, jacket);
    box(elbow, 0, -.25, 0, .17, .13, .2, skin); return pivot;
  });
  const legs = [-1, 1].map((side) => {
    const pivot = new THREE.Group(); pivot.position.set(side * .135, .51, 0); body.add(pivot);
    box(pivot, 0, -.13, 0, .19, .27, .23, 0x27324a);
    const knee = new THREE.Group(); knee.position.y = -.27; pivot.add(knee); knees.push(knee);
    shins.push(box(knee, 0, -.09, 0, .18, .2, .22, 0x27324a));
    feet.push(box(knee, 0, -.2, -.045, .22, .12, .33, 0x4c4e4b)); return pivot;
  });
  const cup = new THREE.Group(); cup.position.set(0, -.27, -.11); elbows[1].add(cup); cup.visible = false;
  const documentFolder = new THREE.Group(); documentFolder.position.set(0, -.25, -.13); elbows[0].add(documentFolder); documentFolder.visible = false;
  box(documentFolder, 0, 0, 0, .43, .035, .55, 0xebddba);
  box(documentFolder, 0, .027, -.035, .35, .025, .43, 0xfffcf0);
  for (let i = 0; i < 3; i++) box(documentFolder, 0, .044, -.14 + i * .09, .24, .008, .017, 0x8ba2ab, false);
  const ring = new THREE.Mesh(new THREE.RingGeometry(.49, .62, 4), new THREE.MeshBasicMaterial({ color: colorByStatus[member.status] || 0x9eafbd, transparent: true, opacity: .85, side: THREE.DoubleSide, depthWrite: false }));
  ring.rotation.x = -Math.PI / 2; ring.rotation.z = Math.PI / 4; ring.position.y = .08; group.add(ring);
  const select = new THREE.Mesh(new THREE.RingGeometry(.67, .77, 4), new THREE.MeshBasicMaterial({ color: 0xffe49b, transparent: true, opacity: 1, side: THREE.DoubleSide, depthWrite: false }));
  select.rotation.x = -Math.PI / 2; select.rotation.z = Math.PI / 4; select.position.y = .09; select.visible = false; group.add(select);
  const alert = new THREE.Group(); alert.position.set(0, 2.04, 0); group.add(alert); alert.visible = false;
  box(alert, 0, 0, 0, .27, .38, .12, 0xf49b89); box(alert, 0, .045, -.069, .055, .16, .02, 0x573d3c, false); box(alert, 0, -.1, -.069, .055, .045, .02, 0x573d3c, false);
  group.traverse((o) => { if (o.isMesh) o.userData.memberId = String(member.id); });
  const phone = new THREE.Group(); head.add(phone); phone.position.set(.25, -.06, 0); box(phone, 0, 0, 0, .12, .3, .09, 0x203b48); box(phone, .065, .02, 0, .015, .19, .06, 0xa6dbcf); phone.visible = false;
  return { group, body, head, phone, arms, elbows, legs, knees, shins, feet, cup, documentFolder, ring, select, alert, role };
}
