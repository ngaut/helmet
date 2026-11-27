// The room around the wearer, for the turret camera to look at (and for Jarvis to describe):
// a whiteboard, a table with a mug and a book, a plant, a mannequin, and two target stickers,
// one of them on a cart that slides along the far wall. World frame: millimetres, y up, the
// wearer's head at the origin facing +z, the wearer's right is -x.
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

const std = (color, extra = {}) => new THREE.MeshStandardMaterial({ color, roughness: 0.7, metalness: 0.05, ...extra });

export class Room {
  constructor(scene) {
    const g = new THREE.Group();
    this.group = g;
    scene.add(g);
    const FLOOR = -1600;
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
      new THREE.MeshBasicMaterial({ map: label('HELMET 42\nlab notes: visor test 14:00', 1024, 570, { size: 170 }) }));
    board.position.set(0, 100, 3990);
    board.rotation.y = Math.PI;
    g.add(board);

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
    g.add(table);

    // plant on the right
    const pot = new THREE.Mesh(new THREE.CylinderGeometry(180, 140, 360, 24), std('#c46a3a'));
    pot.position.set(-1700, FLOOR + 180, 2300);
    g.add(pot);
    for (let i = 0; i < 7; i++) {
      const leaf = new THREE.Mesh(new THREE.SphereGeometry(170 - i * 8, 16, 12), std('#2f8a3e'));
      const a = i * 0.9;
      leaf.position.set(-1700 + Math.cos(a) * 120, FLOOR + 520 + i * 70, 2300 + Math.sin(a) * 120);
      g.add(leaf);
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
    g.add(man);

    // target stickers: one on the right wall, one on a cart sliding along the far wall
    const tex = bullseye();
    const sticker = (r) => new THREE.Mesh(new THREE.CircleGeometry(r, 48), new THREE.MeshBasicMaterial({ map: tex }));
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
    g.add(new THREE.AmbientLight(0xffffff, 0.18));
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
