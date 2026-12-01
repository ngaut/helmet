// The helmet in 3D (three.js r128, vendored): our CAD parts, the visor turned by the simulated
// receiver's servo travel about the model's own pivot, the pinions geared to it, the crown turret
// turned by its controller, both badge screens in their bezels, the room around the wearer, and
// the turret camera's own view (inset, and pictures for Jarvis). Drag to orbit, wheel to zoom.
//
// The CAD frame has the face along +z and the wearer's right along +x (left-handed); it is
// mirrored in x here so that the world is right-handed: face +z, wearer's right -x, and the
// turret camera's pictures are not mirror images.
// SPDX-License-Identifier: Apache-2.0

/* global THREE */

import { Room } from './scene.js';

const D2R = Math.PI / 180;
// The XIAO ESP32S3 Sense's camera as now shipped: a fixed-focus OV5640 (Seeed stopped the OV2640,
// then the OV3660). Seeed publishes no lens data for it; a usual 1/4" OV5640 module with a 4.1 mm
// lens sees about 68 deg diagonally, 55 x 42 (to check on the real part). VGA JPEG frames, as the
// ESP32-S3 streams them.
export const CAM_W = 640, CAM_H = 480, CAM_VFOV = 42;
export const CAM_HFOV = 2 * Math.atan(Math.tan((CAM_VFOV / 2) * Math.PI / 180) * CAM_W / CAM_H) * 180 / Math.PI;
const CAM_EXPOSURE = 1.2;                                   // the camera's auto exposure, for a dim room

// Is WebGL drawn on the CPU (SwiftShader, llvmpipe: headless Chrome, a machine without a usable GPU)?
// Then the helmet costs about a second a frame with antialiasing, so it is drawn without.
function softwareGL() {
  try {
    const gl = document.createElement('canvas').getContext('webgl');
    const info = gl && gl.getExtension('WEBGL_debug_renderer_info');
    const name = gl ? String(gl.getParameter(info ? info.UNMASKED_RENDERER_WEBGL : gl.RENDERER)) : '';
    gl?.getExtension('WEBGL_lose_context')?.loseContext();
    return /swiftshader|llvmpipe|softpipe|software|basic render/i.test(name);
  } catch {
    return false;
  }
}
const VIRTUAL = !!globalThis.__virtual;      // the film's and the tests' virtual clock: every frame, full quality

export class HelmetView {
  constructor(el) {
    this.el = el;
    this.software = !VIRTUAL && softwareGL();
    const r = new THREE.WebGLRenderer({ antialias: !this.software, alpha: true });
    // The drawing's resolution: the screen's, lowered while a frame costs too much (see render).
    this.fullRatio = Math.min(2, devicePixelRatio || 1);
    this.ratio = this.fullRatio;
    this.cost = 0;                           // ms the main thread spends on a frame of the 3D view (average)
    this.frames = 0;
    r.setPixelRatio(this.ratio);
    r.outputEncoding = THREE.sRGBEncoding;
    r.toneMapping = THREE.ACESFilmicToneMapping;
    r.toneMappingExposure = 1.0;
    r.autoClear = false;
    el.appendChild(r.domElement);
    this.r = r;
    this.sc = new THREE.Scene();
    this.cam = new THREE.PerspectiveCamera(28, 4 / 3, 10, 20000);
    this.sc.add(new THREE.HemisphereLight(0xdfeeff, 0x20262e, 0.75));
    const k = new THREE.DirectionalLight(0xffffff, 0.85);
    k.position.set(-300, 500, 400);
    this.sc.add(k);
    const k2 = new THREE.DirectionalLight(0x9fd8ff, 0.45);
    k2.position.set(400, 100, -500);
    this.sc.add(k2);
    this.room = new Room(this.sc);
    this.head = new THREE.Group();           // turns with the wearer's head pose
    this.sc.add(this.head);
    this.tcam = new THREE.PerspectiveCamera(CAM_VFOV, CAM_W / CAM_H, 20, 20000);
    this.snapTarget = new THREE.WebGLRenderTarget(CAM_W, CAM_H, { encoding: THREE.sRGBEncoding });
    this.pivot = null;
    this.open = 100;
    this.turret = { yaw: 0, pitch: 0, light: false };
    this.yaw = 0.75; this.pitch = 0.22; this.dist = 950; this.target = [0, 15, 0];
    this.screens = {};
    this.loaded = false;
    this.inset = null;                       // {x, y, w, h} in CSS px of the stage, for the turret view
    let drag = null;
    el.addEventListener('pointerdown', (e) => {
      if (e.target !== r.domElement) return;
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
    this.ratio = cfg.ratio || 0;             // servo pinions turn this many times the visor angle
    this.model = new THREE.Group();
    this.model.scale.x = -1;                 // CAD frame (left-handed) -> world (right-handed)
    this.head.add(this.model);
    this.pivot = new THREE.Group();
    this.pivot.position.set(0, py, pz);
    this.model.add(this.pivot);
    this.gears = [];
    // The turret, in the CAD preview's frame: yaw about C, pitch about the sensor head's axis.
    const C = cfg.C || [0, 0, 0];
    this.C = C;
    this.hy = cfg.hy || 0;
    this.yawG = new THREE.Group();
    this.yawG.position.set(C[0], 0, C[2]);
    this.pitchG = new THREE.Group();
    this.pitchG.position.set(0, this.hy, 0);
    this.yawG.add(this.pitchG);
    this.model.add(this.yawG);
    const boxes = {};
    this.parts = {};
    for (const p of model.parts) {
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.BufferAttribute(p.v, 3));
      g.setIndex(new THREE.BufferAttribute(p.i, 1));
      g.computeVertexNormals();
      // The colours are paint (sRGB); three.js r128 takes a hex as linear, which showed every part
      // much lighter than ordered (the dark grey brow band and chin bar came out near white).
      const mat = new THREE.MeshStandardMaterial({ color: new THREE.Color(p.color).convertSRGBToLinear(),
        roughness: 0.55, metalness: 0.08, side: THREE.DoubleSide });
      // 2 mm deep smoke PETG: about 15-20 % of the light through, glossy
      if (p.name === 'visor_shield') Object.assign(mat, { transparent: true, opacity: 0.84, roughness: 0.08, metalness: 0.35, depthWrite: false });
      if (p.name === 'turret_led') { mat.emissive = new THREE.Color('#34e0ff'); mat.emissiveIntensity = 0; }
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
        m.position.set(-C[0], -this.hy, -C[2]);
        this.pitchG.add(m);
      } else if (p.moving) {
        m.position.set(0, -py, -pz);
        this.pivot.add(m);
      } else {
        this.model.add(m);
      }
      g.computeBoundingBox();
      boxes[p.name] = g.boundingBox;
      this.parts[p.name] = m;
    }
    // The turret camera: at the lens, looking along the sensor head's +z (CAD frame).
    const lens = boxes.turret_lens;
    this.lens = lens ? lens.getCenter(new THREE.Vector3()) : null;
    this.hasTurret = !!(lens && this.parts.turret_stage);
    // The badge screens sit in the ear bezels (bezel_l = the left ear in the CAD): a disc on the
    // outer face of each, in the head frame so that the screens are not mirrored.
    for (const [name, side] of [['bezel_l', 'left'], ['bezel_r', 'right']]) {
      const b = boxes[name];
      if (!b) continue;
      const c = b.getCenter(new THREE.Vector3());
      const size = b.getSize(new THREE.Vector3());
      const outward = c.x < 0 ? -1 : 1;                       // CAD frame
      const worldX = -(outward > 0 ? b.max.x + 0.4 : b.min.x - 0.4);
      const radius = Math.min(size.y, size.z) * 0.36;
      const canvas = document.createElement('canvas');
      canvas.width = canvas.height = 360;
      const tex = new THREE.CanvasTexture(canvas);
      tex.encoding = THREE.sRGBEncoding;
      const disc = new THREE.Mesh(new THREE.CircleGeometry(radius, 64),
        new THREE.MeshBasicMaterial({ map: tex, toneMapped: false }));
      disc.position.set(worldX, c.y, c.z);
      disc.rotation.y = -outward * Math.PI / 2;               // facing out, in the world
      this.head.add(disc);
      this.screens[side] = { canvas, ctx: canvas.getContext('2d'), tex };
    }
    this.setTurretAttached(true);
    this.loaded = true;
  }

  setTurretAttached(on) {
    if (this.yawG) this.yawG.visible = on;
    this.turretAttached = on;
  }

  // A badge frame (ImageData 360x360) into its bezel.
  screen(side, image) {
    const s = this.screens[side];
    if (!s) return;
    s.ctx.putImageData(image, 0, 0);
    s.tex.needsUpdate = true;
  }

  // travel 0 = closed .. 1 = open; pose in degrees (+ nod down, + right ear down, + turn right);
  // turret {yaw (+ right), pitch (+ up), light}.
  pose(travel, pose, turret) {
    if (this.pivot) this.pivot.rotation.x = -travel * this.open * D2R;
    for (const gp of this.gears || []) gp.rotation.x = travel * this.open * this.ratio * D2R;
    if (this.yawG) {
      this.yawG.rotation.y = turret.yaw * D2R;             // in the mirrored CAD frame: + = the wearer's right
      this.pitchG.rotation.x = -turret.pitch * D2R;
      const led = this.parts.turret_led;
      if (led) led.material.emissiveIntensity = turret.light ? 2.2 : 0;
    }
    this.head.rotation.set(pose.pitch * D2R, -pose.yaw * D2R, pose.roll * D2R, 'YXZ');
    this.sc.updateMatrixWorld();
    this._placeTurretCamera();
  }

  _placeTurretCamera() {
    if (!this.hasTurret) return;
    const local = (x, y, z) => new THREE.Vector3(x - this.C[0], y - this.hy, z - this.C[2]).applyMatrix4(this.pitchG.matrixWorld);
    const l = this.lens;
    const at = local(l.x, l.y, l.z + 4);
    const ahead = local(l.x, l.y, l.z + 1000);
    const up = local(l.x, l.y + 1000, l.z).sub(local(l.x, l.y, l.z)).normalize();
    this.tcam.position.copy(at);
    this.tcam.up.copy(up);
    this.tcam.lookAt(ahead);
    this.tcam.updateMatrixWorld();
  }

  // Where a world point is in the turret camera: bearings in degrees (+ right, + up), the pixel
  // position in a w x h picture, and whether it is in the picture.
  bearing(p, w = CAM_W, h = CAM_H) {
    const v = p.clone().applyMatrix4(this.tcam.matrixWorldInverse);
    const yaw = Math.atan2(v.x, -v.z) / D2R;
    const pitch = Math.atan2(v.y, Math.hypot(v.x, v.z)) / D2R;
    const ndc = p.clone().project(this.tcam);
    const inView = v.z < 0 && Math.abs(ndc.x) <= 1 && Math.abs(ndc.y) <= 1;
    return { yaw, pitch, x: (ndc.x + 1) / 2 * w, y: (1 - ndc.y) / 2 * h, dist: -v.z, inView };
  }

  // How long until the 3D view should be drawn again (ms): it may take about a fifth of the main
  // thread, so that a slow GPU (or none) never holds up the firmware, the radio and the turret.
  wait(sinceLast) {
    return VIRTUAL ? 0 : Math.max(0, this.cost * 4 - sinceLast);
  }

  render(inset) {
    const t0 = performance.now();
    this.draw(inset);
    if (VIRTUAL || (++this.frames % 8 && this.cost)) return;          // measured every 8th frame
    // The GPU finishes the frame later; reading one pixel waits for it, so the cost is the real one.
    this.r.getContext().readPixels(0, 0, 1, 1, 0x1908, 0x1401, this.px || (this.px = new Uint8Array(4)));
    const dt = performance.now() - t0;
    this.cost = this.cost ? this.cost * 0.8 + dt * 0.2 : dt;
    // Too slow for a fluid view: draw fewer pixels (down to a third of the screen's); fast again: more.
    const next = this.cost > 30 ? Math.max(this.fullRatio / 3, this.ratio * 0.8)
      : this.cost < 8 ? Math.min(this.fullRatio, this.ratio / 0.8) : this.ratio;
    if (Math.abs(next - this.ratio) > 1e-3) {
      this.ratio = next;
      this.r.setPixelRatio(next);
      this.resize();
      this.cost = 0;                         // measure again at the new size
    }
  }

  draw(inset) {
    const r = this.r;
    const W = this.el.clientWidth, H = this.el.clientHeight;
    const [tx, ty, tz] = this.target;
    this.cam.position.set(tx + this.dist * Math.sin(this.yaw) * Math.cos(this.pitch),
      ty + 5 + this.dist * Math.sin(this.pitch), tz + this.dist * Math.cos(this.yaw) * Math.cos(this.pitch));
    this.cam.lookAt(tx, ty, tz);
    r.setRenderTarget(null);
    r.setScissorTest(false);
    r.setViewport(0, 0, W, H);
    r.clear();
    r.render(this.sc, this.cam);
    if (inset && this.hasTurret && this.turretAttached) {       // the turret camera's live view
      const { x, y, w, h } = inset;
      r.setScissorTest(true);
      r.setScissor(x, H - y - h, w, h);
      r.setViewport(x, H - y - h, w, h);
      r.setClearColor(0x000000, 1);
      r.clear();
      r.toneMappingExposure = CAM_EXPOSURE;
      r.render(this.sc, this.tcam);
      r.toneMappingExposure = 1.0;
      r.setClearColor(0x000000, 0);
      r.setScissorTest(false);
      r.setViewport(0, 0, W, H);
    }
  }

  // One picture from the turret camera, as a JPEG (base64) for Jarvis.
  snapshot(quality = 0.85) {
    const r = this.r;
    r.setRenderTarget(this.snapTarget);
    r.setClearColor(0x000000, 1);
    r.clear();
    r.toneMappingExposure = CAM_EXPOSURE;
    r.render(this.sc, this.tcam);
    r.toneMappingExposure = 1.0;
    const px = new Uint8Array(CAM_W * CAM_H * 4);
    r.readRenderTargetPixels(this.snapTarget, 0, 0, CAM_W, CAM_H, px);
    r.setRenderTarget(null);
    r.setClearColor(0x000000, 0);
    const c = document.createElement('canvas');
    c.width = CAM_W;
    c.height = CAM_H;
    const g = c.getContext('2d');
    const img = g.createImageData(CAM_W, CAM_H);
    for (let y = 0; y < CAM_H; y++) {                         // GL rows run bottom-up
      img.data.set(px.subarray((CAM_H - 1 - y) * CAM_W * 4, (CAM_H - y) * CAM_W * 4), y * CAM_W * 4);
    }
    g.putImageData(img, 0, 0);
    return c.toDataURL('image/jpeg', quality).split(',')[1];
  }
}
