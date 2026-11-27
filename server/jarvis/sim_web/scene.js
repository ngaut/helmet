// The room around the wearer, for the turret camera to look at (and for Jarvis to describe).
// The standard room: a whiteboard, a table with a mug and a book, a plant, a mannequin. A random
// room (random(seed)): five to seven things from a small library (mugs, books, bottles, balls,
// boxes, cones, plants, lamps, signs with words), in random colours and places, under random
// light, with a manifest of what is where, for checking what Jarvis says it sees (eval.js).
// Always: two target stickers, one on a cart that slides along the far wall.
// World frame: millimetres, y up, the wearer's head at the origin facing +z, the wearer's right is -x.
// SPDX-License-Identifier: Apache-2.0

/* global THREE */

function label(text, w, h, opts = {}) {
  const c = document.createElement('canvas');
  c.width = w;
  c.height = h;
  const g = c.getContext('2d');
  g.fillStyle = opts.bg || '#f4f4ef';
  g.fillRect(0, 0, w, h);
  g.fillStyle = opts.ink || '#1d2a3a';
  g.textAlign = 'center';
  g.textBaseline = 'middle';
  const lines = text.split('\n');
  lines.forEach((line, i) => {
    g.font = `${i === 0 ? 700 : 500} ${i === 0 ? opts.size || 120 : (opts.size || 120) * 0.42}px -apple-system, Helvetica, Arial, sans-serif`;
    g.fillText(line, w / 2, h * (lines.length === 1 ? 0.5 : 0.36 + i * 0.3));
  });
  const t = new THREE.CanvasTexture(c);
  t.encoding = THREE.sRGBEncoding;
  t.anisotropy = 4;
  return t;
}

function bullseye() {
  const c = document.createElement('canvas');
  c.width = c.height = 256;
  const g = c.getContext('2d');
  for (let i = 0; i < 5; i++) {
    g.fillStyle = i % 2 ? '#ffffff' : '#e0262b';
    g.beginPath();
    g.arc(128, 128, 126 - i * 25, 0, Math.PI * 2);
    g.fill();
  }
  const t = new THREE.CanvasTexture(c);
  t.encoding = THREE.sRGBEncoding;
  return t;
}

const FLOOR = -1600;                      // the floor, below the wearer's head (mm)
// The room is not tone mapped (the helmet's showcase look is): a camera's processing keeps colours
// saturated, while the ACES curve turned reds pink and oranges yellow in the turret's pictures.
const std = (color, extra = {}) => new THREE.MeshStandardMaterial({ color, roughness: 0.7, metalness: 0.05, toneMapped: false, ...extra });

export const COLORS = {
  red: '#c4101c', blue: '#1a3bb0', green: '#1f8a3a', yellow: '#e8c01a', orange: '#e8641a',
  purple: '#6a2a9a', white: '#eeeeea', black: '#0c0d0f',
};
const WORDS = ['EXIT', 'LAB 7', 'OPEN', 'STOP', 'ROOM 12', 'HELLO', 'TEST 3', 'DOCK', 'ZONE B', '42'];
const KINDS = ['mug', 'book', 'bottle', 'ball', 'box', 'cone', 'plant', 'lamp', 'sign'];
const TURRET_Y = 200;                     // the turret's camera, above the head origin (mm)
const SCALE = 1.5;

function prng(seed) {                     // mulberry32
  let s = seed >>> 0 || 1;
  return () => {
    s = (s + 0x6d2b79f5) | 0;
    let t = Math.imul(s ^ (s >>> 15), 1 | s);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// One thing, standing on a small table at the origin of its group; returns [group, top y, label].
function thing(kind, color, rnd) {
  const g = new THREE.Group();
  const c = COLORS[color];
  const stand = new THREE.Mesh(new THREE.CylinderGeometry(260, 260, 30, 32), std('#7d6a55'));
  stand.position.y = FLOOR + 720;
  const post = new THREE.Mesh(new THREE.CylinderGeometry(30, 40, 705, 12), std('#4a4038'));
  post.position.y = FLOOR + 352;
  g.add(stand, post);
  const top = FLOOR + 735;
  const item = new THREE.Group();          // the thing itself, half as big again as life: the
  item.position.y = top;                   // camera sees it at 1.5-2.5 m, as across a room
  item.scale.setScalar(SCALE);
  g.add(item);
  const add = (geo, mat, y, x = 0) => { const m = new THREE.Mesh(geo, mat); m.position.set(x, y, 0); item.add(m); return m; };
  let text = null;
  switch (kind) {
    case 'mug':
      add(new THREE.CylinderGeometry(60, 55, 140, 32), std(c, { roughness: 0.35 }), 70);
      add(new THREE.TorusGeometry(40, 12, 12, 24), std(c, { roughness: 0.35 }), 75, 65).rotation.y = Math.PI / 2;
      break;
    case 'book':
      add(new THREE.BoxGeometry(260, 50, 340), std(c), 25).rotation.y = rnd() * 0.8;
      break;
    case 'bottle':
      add(new THREE.CylinderGeometry(55, 55, 220, 24), std(c, { roughness: 0.2 }), 110);
      add(new THREE.CylinderGeometry(22, 40, 90, 20), std(c, { roughness: 0.2 }), 265);
      add(new THREE.CylinderGeometry(24, 24, 25, 16), std('#222'), 320);
      break;
    case 'ball':
      add(new THREE.SphereGeometry(110, 32, 24), std(c, { roughness: 0.5 }), 110);
      break;
    case 'box':
      add(new THREE.BoxGeometry(220, 220, 220), std(c), 110).rotation.y = rnd();
      break;
    case 'cone':
      add(new THREE.ConeGeometry(110, 320, 32), std('#e8641a'), 160);
      add(new THREE.CylinderGeometry(62, 75, 50, 32), std('#f2f2f2'), 175);
      color = 'orange';
      break;
    case 'plant':
      add(new THREE.CylinderGeometry(110, 85, 200, 24), std(c), 100);
      for (let i = 0; i < 6; i++) {
        const a = i * 1.1;
        add(new THREE.SphereGeometry(95 - i * 6, 16, 12), std('#2f8a3e'), 260 + i * 45, Math.cos(a) * 60).position.z = Math.sin(a) * 60;
      }
      color = 'green';
      break;
    case 'lamp':
      add(new THREE.CylinderGeometry(90, 100, 30, 24), std('#333'), 15);
      add(new THREE.CylinderGeometry(12, 12, 380, 12), std('#888', { metalness: 0.6 }), 200);
      add(new THREE.CylinderGeometry(70, 150, 170, 24, 1, true), std(c, { side: THREE.DoubleSide }), 420);
      break;
    case 'sign': {
      text = WORDS[Math.floor(rnd() * WORDS.length)];
      const card = new THREE.Mesh(new THREE.PlaneGeometry(560, 320),
        new THREE.MeshBasicMaterial({ toneMapped: false, map: label(text, 560, 320, { size: 120, bg: '#f4f4ef', ink: c === COLORS.white ? '#111' : c }) }));
      card.position.set(0, 200, 0);
      item.add(card);
      g.userData.faceCard = card;
      break;
    }
    default:
      break;
  }
  return [g, color, text];
}

export class Room {
  constructor(scene) {
    const g = new THREE.Group();
    this.group = g;
    this.furniture = new THREE.Group();     // the standard room's things, or a random room's
    g.add(this.furniture);
    this.manifest = [];
    this.seed = 0;
    scene.add(g);
    this.floor = FLOOR;

    // floor and walls: an 8 x 8 m room, 3 m high
    const floor = new THREE.Mesh(new THREE.PlaneGeometry(8000, 8000), std('#111418', { roughness: 0.95 }));
    floor.rotation.x = -Math.PI / 2;
    floor.position.y = FLOOR;
    g.add(floor);
    const grid = new THREE.GridHelper(8000, 16, 0x2a323b, 0x1e252c);
    grid.position.y = FLOOR + 1;
    g.add(grid);
    const wallMat = std('#14181d', { roughness: 0.95 });
    const ceiling = new THREE.Mesh(new THREE.PlaneGeometry(8000, 8000), std('#101317', { roughness: 0.95 }));
    ceiling.rotation.x = Math.PI / 2;
    ceiling.position.y = FLOOR + 3000;
    g.add(ceiling);
    for (const [x, z, ry] of [[0, 4000, Math.PI], [0, -4000, 0], [4000, 0, -Math.PI / 2], [-4000, 0, Math.PI / 2]]) {
      const w = new THREE.Mesh(new THREE.PlaneGeometry(8000, 3000), wallMat);
      w.position.set(x, FLOOR + 1500, z);
      w.rotation.y = ry;
      g.add(w);
    }

    // whiteboard straight ahead
    const board = new THREE.Mesh(new THREE.PlaneGeometry(1800, 1000),
      new THREE.MeshBasicMaterial({ toneMapped: false, map: label('HELMET 42\nlab notes: visor test 14:00', 1024, 570, { size: 170 }) }));
    board.position.set(0, 100, 3990);
    board.rotation.y = Math.PI;
    this.furniture.add(board);

    // table on the wearer's left with a red mug and a blue book
    const table = new THREE.Group();
    const top = new THREE.Mesh(new THREE.BoxGeometry(1200, 40, 700), std('#8a6a4a'));
    top.position.y = FLOOR + 740;
    table.add(top);
    for (const [x, z] of [[-550, -300], [550, -300], [-550, 300], [550, 300]]) {
      const leg = new THREE.Mesh(new THREE.BoxGeometry(40, 720, 40), std('#5a4632'));
      leg.position.set(x, FLOOR + 360, z);
      table.add(leg);
    }
    const mug = new THREE.Mesh(new THREE.CylinderGeometry(45, 40, 110, 32), std('#c4101c', { roughness: 0.35 }));
    mug.position.set(-200, FLOOR + 815, 0);
    table.add(mug);
    const book = new THREE.Mesh(new THREE.BoxGeometry(240, 40, 320), std('#1a3bb0'));
    book.position.set(250, FLOOR + 780, 50);
    book.rotation.y = 0.3;
    table.add(book);
    table.position.set(1100, 0, 1900);
    this.furniture.add(table);

    // plant on the right
    const pot = new THREE.Mesh(new THREE.CylinderGeometry(180, 140, 360, 24), std('#c46a3a'));
    pot.position.set(-1700, FLOOR + 180, 2300);
    this.furniture.add(pot);
    for (let i = 0; i < 7; i++) {
      const leaf = new THREE.Mesh(new THREE.SphereGeometry(170 - i * 8, 16, 12), std('#2f8a3e'));
      const a = i * 0.9;
      leaf.position.set(-1700 + Math.cos(a) * 120, FLOOR + 520 + i * 70, 2300 + Math.sin(a) * 120);
      this.furniture.add(leaf);
    }

    // a mannequin standing on the right, further back
    const man = new THREE.Group();
    const body = new THREE.Mesh(new THREE.CylinderGeometry(190, 160, 800, 24), std('#3d6f9e'));
    body.position.y = FLOOR + 1100;
    const legs = new THREE.Mesh(new THREE.CylinderGeometry(150, 130, 700, 24), std('#2b2f36'));
    legs.position.y = FLOOR + 350;
    const head = new THREE.Mesh(new THREE.SphereGeometry(120, 24, 18), std('#e2c4a8'));
    head.position.y = FLOOR + 1630;
    man.add(body, legs, head);
    man.position.set(-1000, 0, 3300);
    this.furniture.add(man);
    this.standard = this.furniture;

    // target stickers: one on the right wall, one on a cart sliding along the far wall
    const tex = bullseye();
    const sticker = (r) => new THREE.Mesh(new THREE.CircleGeometry(r, 48), new THREE.MeshBasicMaterial({ map: tex, toneMapped: false }));
    this.targets = [];
    const fixed = sticker(130);
    fixed.position.set(-3990, -150, 1500);
    fixed.rotation.y = Math.PI / 2;
    g.add(fixed);
    this.targets.push({ name: 'wall target', mesh: fixed, r: 130 });
    const cart = new THREE.Group();
    const cartBody = new THREE.Mesh(new THREE.BoxGeometry(500, 300, 300), std('#5b6570'));
    cartBody.position.y = FLOOR + 300;
    const mast = new THREE.Mesh(new THREE.BoxGeometry(40, 1200, 40), std('#9aa3ad'));
    mast.position.y = FLOOR + 1000;
    const moving = sticker(150);
    moving.position.set(0, FLOOR + 1500, -25);
    moving.rotation.y = Math.PI;
    cart.add(cartBody, mast, moving);
    cart.position.set(0, 0, 3300);
    g.add(cart);
    this.cart = cart;
    this.targets.push({ name: 'moving target', mesh: moving, r: 150 });

    // light
    const lamp = new THREE.PointLight(0xfff4e0, 0.9, 12000, 1.2);
    lamp.position.set(0, FLOOR + 2900, 1200);
    g.add(lamp);
    this.lamp = lamp;
    this.ambient = new THREE.AmbientLight(0xffffff, 0.18);
    g.add(this.ambient);
  }

  // A random room (seed > 0), or the standard one (seed 0). Returns the manifest: what is where,
  // as the turret would aim at it (yaw + to the wearer's right, pitch + up, degrees).
  random(seed) {
    this.group.remove(this.furniture);
    this.seed = seed | 0;
    this.manifest = [];
    if (!this.seed) {
      this.furniture = this.standard;
      this.group.add(this.furniture);
      this.lamp.intensity = 0.9;
      this.lamp.color.set(0xfff4e0);
      this.ambient.intensity = 0.18;
      return this.manifest;
    }
    const rnd = prng(this.seed);
    this.furniture = new THREE.Group();
    const n = 5 + Math.floor(rnd() * 3);
    const yaws = [];
    while (yaws.length < n) {                 // spread out: at least 28 degrees apart
      const y = -150 + rnd() * 300;
      if (yaws.every((o) => Math.abs(o - y) >= 28)) yaws.push(y);
    }
    const names = Object.keys(COLORS);
    yaws.forEach((yaw, i) => {
      const kind = KINDS[Math.floor(rnd() * KINDS.length)];
      const [obj, color, text] = thing(kind, names[Math.floor(rnd() * names.length)], rnd);
      const dist = 1500 + rnd() * 1000;
      const a = (yaw * Math.PI) / 180;
      obj.position.set(-Math.sin(a) * dist, 0, Math.cos(a) * dist);
      obj.lookAt(0, obj.position.y, 0);       // its front (and a sign's face) towards the wearer
      if (obj.userData.faceCard) obj.userData.faceCard.rotation.y = 0;
      this.furniture.add(obj);
      const y = FLOOR + 735 + SCALE * (kind === 'sign' ? 200 : 140);
      this.manifest.push({ id: i + 1, kind, color, text, yaw: +yaw.toFixed(1),
        pitch: +((Math.atan2(y - TURRET_Y, dist) * 180) / Math.PI).toFixed(1), dist: Math.round(dist) });
    });
    this.group.add(this.furniture);
    this.lamp.intensity = 0.5 + rnd() * 0.7;
    this.lamp.color.setHSL(0.08 + rnd() * 0.5, 0.25, 0.92);
    this.ambient.intensity = 0.1 + rnd() * 0.15;
    return this.manifest;
  }

  // The cart slides along the far wall (about 18 s per round trip).
  update(tMs) {
    this.cart.position.x = Math.sin(tMs / 2900) * 1900;
  }

  // World position of a target's centre.
  where(target) {
    const p = new THREE.Vector3();
    target.mesh.getWorldPosition(p);
    return p;
  }
}
