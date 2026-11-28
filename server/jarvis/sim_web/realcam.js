// A real camera in place of the turret's simulated one: any camera the browser can open, such as
// an iPhone through macOS Continuity Camera. Pictures for Jarvis are taken from it at the turret
// camera's size (640 x 480, cut from the middle of the frame to 4:3, as the OV5640 delivers VGA).
// The page asks for camera access only when the wearer picks one.
// SPDX-License-Identifier: Apache-2.0

const KEY = 'helmet-sim.camera';

export class RealCamera {
  constructor(video) {
    this.video = video;
    this.stream = null;
    this.label = '';
    this.deviceId = '';
  }

  get live() {
    return !!this.stream && this.stream.getVideoTracks().some((t) => t.readyState === 'live') && this.video.videoWidth > 0;
  }

  // The cameras there are. Labels need the access the first call asks for.
  async list(ask = true) {
    if (!navigator.mediaDevices?.enumerateDevices) return [];
    let devs = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === 'videoinput');
    if (ask && devs.every((d) => !d.label)) {
      const s = await navigator.mediaDevices.getUserMedia({ video: true });
      s.getTracks().forEach((t) => t.stop());
      devs = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === 'videoinput');
    }
    return devs.map((d) => ({ id: d.deviceId, label: d.label || 'camera' }));
  }

  async open(deviceId) {
    this.close();
    const s = await navigator.mediaDevices.getUserMedia({
      video: { deviceId: deviceId ? { exact: deviceId } : undefined, width: { ideal: 1920 }, height: { ideal: 1080 } },
      audio: false,
    });
    this.stream = s;
    this.video.srcObject = s;
    await this.video.play().catch(() => {});
    for (let i = 0; i < 50 && !this.video.videoWidth; i++) await new Promise((r) => setTimeout(r, 100));
    const track = s.getVideoTracks()[0];
    this.label = track?.label || 'camera';
    this.deviceId = track?.getSettings?.().deviceId || deviceId || '';
    try { localStorage.setItem(KEY, this.deviceId); } catch { /* storage off */ }
    track?.addEventListener('ended', () => this.close());
    return this.label;
  }

  close() {
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
    this.video.srcObject = null;
  }

  forget() {
    this.close();
    try { localStorage.removeItem(KEY); } catch { /* */ }
  }

  // The camera picked last time, if the browser still lets this page use cameras without asking.
  async reopen() {
    let id = '';
    try { id = localStorage.getItem(KEY) || ''; } catch { return null; }
    if (!id) return null;
    try {
      const p = await navigator.permissions?.query({ name: 'camera' });
      if (p && p.state !== 'granted') return null;
      if (!(await this.list(false)).some((d) => d.id === id)) return null;
      return await this.open(id);
    } catch { return null; }
  }

  // A w x h JPEG (base64) from the middle of the frame.
  snapshot(w = 640, h = 480, quality = 0.85) {
    const v = this.video, vw = v.videoWidth, vh = v.videoHeight;
    if (!vw) return null;
    const scale = Math.max(w / vw, h / vh);
    const sw = w / scale, sh = h / scale;
    const c = document.createElement('canvas');
    c.width = w;
    c.height = h;
    c.getContext('2d').drawImage(v, (vw - sw) / 2, (vh - sh) / 2, sw, sh, 0, 0, w, h);
    return c.toDataURL('image/jpeg', quality).split(',')[1];
  }
}
