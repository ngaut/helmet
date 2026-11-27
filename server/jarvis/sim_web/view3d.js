// The helmet in 3D (three.js r128, vendored): our CAD parts, the visor turned by the simulated
// receiver's servo travel about the model's own pivot, and both badge screens shown in their
// bezels. Drag to orbit, wheel to zoom.
// SPDX-License-Identifier: Apache-2.0

/* global THREE */

export class HelmetView {
  constructor(el) {
    this.el = el;
    const r = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    r.setPixelRatio(Math.min(2, devicePixelRatio || 1));
    r.outputEncoding = THREE.sRGBEncoding;
    el.appendChild(r.domElement);
    this.r = r;
    this.sc = new THREE.Scene();
    this.cam = new THREE.PerspectiveCamera(28, 4 / 3, 10, 5000);
    this.sc.add(new THREE.HemisphereLight(0xdfeeff, 0x20262e, 0.75));
    const k = new THREE.DirectionalLight(0xffffff, 0.85);
    k.position.set(-300, 500, 400);
    this.sc.add(k);
    const k2 = new THREE.DirectionalLight(0x9fd8ff, 0.45);
    k2.position.set(400, 100, -500);
    this.sc.add(k2);
    this.head = new THREE.Group();           // turns with the wearer's head pose
    this.sc.add(this.head);
    this.pivot = null;
    this.open = 100;
    this.yaw = 0.75; this.pitch = 0.22; this.dist = 950; this.target = [0, 15, 0];
    this.screens = {};
    this.loaded = false;
    let drag = null;
    el.addEventListener('pointerdown', (e) => {
      drag = [e.clientX, e.clientY, this.yaw, this.pitch];
      el.setPointerCapture(e.pointerId);
    });
    el.addEventListener('pointermove', (e) => {
      if (!drag) return;
      this.yaw = drag[2] - (e.clientX - drag[0]) * 0.008;
      this.pitch = Math.max(-1.2, Math.min(1.4, drag[3] + (e.clientY - drag[1]) * 0.006));
    });
    el.addEventListener('pointerup', () => { drag = null; });
    el.addEventListener('wheel', (e) => {
      e.preventDefault();
      this.dist = Math.max(400, Math.min(1900, this.dist * (1 + e.deltaY * 0.001)));
    }, { passive: false });
    new ResizeObserver(() => this.resize()).observe(el);
    this.resize();
  }

  resize() {
    const w = this.el.clientWidth, h = this.el.clientHeight;
    if (!w || !h) return;
    this.r.setSize(w, h, false);
    this.cam.aspect = w / h;
    this.cam.updateProjectionMatrix();
  }

  load(model) {
    const cfg = model.cfg || {};
    const [py, pz] = cfg.pivot || [0, 0];
    this.open = cfg.open || 100;
    // The model's own frame (the visor turns about x at the pivot, as in the preview); turned so
    // that the face looks along +z, where the wearer's right is -x.
    this.model = new THREE.Group();
    this.head.add(this.model);
    this.pivot = new THREE.Group();
    this.pivot.position.set(0, py, pz);
    this.model.add(this.pivot);
    this.ratio = cfg.ratio || 0;           // servo pinions turn this many times the visor angle
    this.gears = [];
    // The turret (CAD preview's frame): yaw about C, pitch about the sensor head's axis.
    const C = cfg.C || [0, 0, 0];
    this.yawG = new THREE.Group();
    this.yawG.position.set(C[0], 0, C[2]);
    this.pitchG = new THREE.Group();
    this.pitchG.position.set(0, cfg.hy || 0, 0);
    this.yawG.add(this.pitchG);
    this.model.add(this.yawG);
    this.turret = { yaw: 0, pitch: 0 };
    const boxes = {};
    for (const p of model.parts) {
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.BufferAttribute(p.v, 3));
      g.setIndex(new THREE.BufferAttribute(p.i, 1));
      g.computeVertexNormals();
      const mat = new THREE.MeshStandardMaterial({ color: p.color, roughness: 0.45, metalness: 0.12, side: THREE.DoubleSide });
      if (p.name === 'visor_shield') Object.assign(mat, { transparent: true, opacity: 0.38, roughness: 0.06, metalness: 0.25, depthWrite: false });
      if (p.name === 'visor_skin') Object.assign(mat, { transparent: true, opacity: 0.7, roughness: 0.05, metalness: 0.3 });
      if (p.name === 'led_diffuser') { mat.emissive = new THREE.Color('#f4f8ff'); mat.emissiveIntensity = 0.8; }
      const m = new THREE.Mesh(g, mat);
      if (p.name === 'visor_shield') m.renderOrder = 2;
      if (p.gear && cfg.gear) {
        const gp = new THREE.Group();
        gp.position.set(0, cfg.gear[0], cfg.gear[1]);
        m.position.set(0, -cfg.gear[0], -cfg.gear[1]);
        gp.add(m);
        this.model.add(gp);
        this.gears.push(gp);
      } else if (p.tur === 'yaw') {
        m.position.set(-C[0], 0, -C[2]);
        this.yawG.add(m);
      } else if (p.tur === 'pitch') {
        m.position.set(-C[0], -(cfg.hy || 0), -C[2]);
        this.pitchG.add(m);
      } else if (p.moving) {
        m.position.set(0, -py, -pz);
        this.pivot.add(m);
      } else {
        this.model.add(m);
      }
      g.computeBoundingBox();
      boxes[p.name] = g.boundingBox;
    }
    const face = boxes.visor_shield || boxes.visor;
    const flip = face && (face.min.z + face.max.z) / 2 < 0;
    this.model.rotation.y = flip ? Math.PI : 0;
    // The badge screens sit in the ear bezels: a disc on the outer face of each.
    for (const name of ['bezel_l', 'bezel_r']) {
      const b = boxes[name];
      if (!b) continue;
      const sign = (b.min.x + b.max.x) / 2 < 0 ? -1 : 1;          // outward, in the model frame
      const side = sign * (flip ? -1 : 1) < 0 ? 'right' : 'left';  // the wearer's right is -x
      const c = new THREE.Vector3();
      b.getCenter(c);
      const size = new THREE.Vector3();
      b.getSize(size);
      const radius = Math.min(size.y, size.z) * 0.36;
      const canvas = document.createElement('canvas');
      canvas.width = canvas.height = 360;
      const tex = new THREE.CanvasTexture(canvas);
      tex.encoding = THREE.sRGBEncoding;
      const disc = new THREE.Mesh(new THREE.CircleGeometry(radius, 64),
        new THREE.MeshBasicMaterial({ map: tex, toneMapped: false }));
      disc.position.set(sign > 0 ? b.max.x + 0.4 : b.min.x - 0.4, c.y, c.z);
      disc.rotation.y = sign * Math.PI / 2;
      this.model.add(disc);
      this.screens[side] = { canvas, ctx: canvas.getContext('2d'), tex };
    }
    this.loaded = true;
  }

  // A badge frame (ImageData 360x360) into its bezel.
  screen(side, image) {
    const s = this.screens[side];
    if (!s) return;
    s.ctx.putImageData(image, 0, 0);
    s.tex.needsUpdate = true;
  }

  // travel 0 = closed .. 1 = open; pose in degrees (+ nod down, + right ear down, + turn right).
  render(travel, pose) {
    if (this.pivot) this.pivot.rotation.x = -travel * this.open * Math.PI / 180;
    for (const gp of this.gears || []) gp.rotation.x = travel * this.open * this.ratio * Math.PI / 180;
    if (this.yawG) {
      this.yawG.rotation.y = this.turret.yaw * Math.PI / 180;
      this.pitchG.rotation.x = -this.turret.pitch * Math.PI / 180;
    }
    const d2r = Math.PI / 180;
    this.head.rotation.set(pose.pitch * d2r, -pose.yaw * d2r, pose.roll * d2r, 'YXZ');
    const [tx, ty, tz] = this.target;
    this.cam.position.set(tx + this.dist * Math.sin(this.yaw) * Math.cos(this.pitch),
      ty + 5 + this.dist * Math.sin(this.pitch), tz + this.dist * Math.cos(this.yaw) * Math.cos(this.pitch));
    this.cam.lookAt(tx, ty, tz);
    this.r.render(this.sc, this.cam);
  }
}
