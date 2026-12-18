"""Jarvis's eyes: the camera on the helmet (the crown turret's, through the camera_snap command)
when the helmet offers one, otherwise the computer's webcam (or a test image).

A frame is taken only when Jarvis calls the `look` tool. By default the camera is opened for
that one frame and released again, so the camera light is on for about a second per look and
never while idle. Nothing is saved unless vision.save_last is on.

macOS asks once whether the app that started the server (Terminal) may use the camera.
"""
import asyncio
import base64
import binascii
import io
import logging
import threading
import time
from pathlib import Path

log = logging.getLogger("jarvis.camera")


def test_picture():
    """A picture with a known answer: a red square, a blue circle and the text HELMET 42 (JPEG)."""
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (1024, 576), (245, 245, 240))
    d = ImageDraw.Draw(img)
    d.rectangle((80, 150, 330, 400), fill=(210, 30, 40))
    d.ellipse((720, 150, 970, 400), fill=(40, 80, 220))
    try:
        font = ImageFont.load_default(size=90)
    except TypeError:                               # Pillow < 10.1
        font = ImageFont.load_default()
    d.text((512, 470), "HELMET 42", fill=(20, 20, 20), font=font, anchor="mm")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return buf.getvalue()


class CameraError(RuntimeError):
    pass


class HelmetCamera:
    """A camera on the helmet itself (the crown turret's). Jarvis asks for one frame with the
    camera_snap command; the helmet answers {"jpg": base64, "w", "h"} in the ack."""

    MAX_BYTES = 2 * 1024 * 1024

    def __init__(self, sess):
        self.sess = sess

    async def capture(self):
        r = await self.sess.call("camera_snap", {}, timeout=4.0)
        if not r.get("ok"):
            raise CameraError(r.get("error") or "the helmet camera gave no picture")
        res = r.get("result") if isinstance(r.get("result"), dict) else {}
        data = res.get("jpg")
        if not isinstance(data, str) or len(data) > self.MAX_BYTES * 4 // 3 + 4:
            raise CameraError("the helmet camera sent no usable picture")
        try:
            jpg = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            raise CameraError("the helmet camera sent a damaged picture") from None
        if not jpg.startswith(b"\xff\xd8"):
            raise CameraError("the helmet camera did not send a JPEG")
        try:
            size = (int(res.get("w") or 0), int(res.get("h") or 0))
        except (TypeError, ValueError):
            size = (0, 0)
        return jpg, size


class Camera:
    def __init__(self, cfg, log_dir):
        self.c = cfg
        self.log_dir = Path(log_dir)
        self._lock = threading.Lock()
        self._cap = None                    # kept only when keep_open is on

    # ------------------------------------------------------------ capture
    async def capture(self):
        """Return (jpeg_bytes, (width, height)) of a fresh frame."""
        src = str(self.c["source"])
        if src.startswith("file:"):
            data = Path(src[5:]).read_bytes()
            return self._encode_file(data)
        return await asyncio.to_thread(self._grab_webcam)

    def _encode_file(self, data):
        from PIL import Image
        img = Image.open(io.BytesIO(data)).convert("RGB")
        return self._to_jpeg(img)

    def _to_jpeg(self, img):
        m = int(self.c["max_side"])
        if max(img.size) > m:
            img.thumbnail((m, m))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=int(self.c["jpeg_quality"]))
        jpg = buf.getvalue()
        if self.c.get("save_last"):
            p = self.log_dir / "last_look.jpg"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(jpg)
        return jpg, img.size

    def _open(self, cv2):
        index = int(self.c["source"]) if str(self.c["source"]).isdigit() else 0
        cap = cv2.VideoCapture(index, cv2.CAP_AVFOUNDATION) if hasattr(cv2, "CAP_AVFOUNDATION") \
            else cv2.VideoCapture(index)
        if not cap.isOpened():
            cap.release()
            raise CameraError(
                "the camera did not open. On macOS: System Settings > Privacy & Security > Camera, "
                "allow Terminal, then restart the Jarvis server.")
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(self.c["width"]))
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(self.c["height"]))
        return cap

    def _grab_webcam(self):
        try:
            import cv2
            from PIL import Image
        except ImportError as e:
            raise CameraError(f"camera support is not installed ({e.name})") from e
        with self._lock:
            t0 = time.monotonic()
            cap = self._cap or self._open(cv2)
            t_open = time.monotonic()
            try:
                frame = self._settled(cap, 0 if self._cap else float(self.c["settle_s"]))
            finally:
                if self.c.get("keep_open"):
                    self._cap = cap
                else:
                    cap.release()
            img = Image.fromarray(frame[:, :, ::-1])            # BGR -> RGB
            out = self._to_jpeg(img)
            log.info("captured %dx%d in %.0f ms (open %.0f ms, exposure %.0f ms)", img.size[0], img.size[1],
                     (time.monotonic() - t0) * 1000, (t_open - t0) * 1000, (time.monotonic() - t_open) * 1000)
            return out

    @staticmethod
    def _settled(cap, max_s):
        """Read frames until auto-exposure has settled: three frames in a row whose mean brightness
        changes by under 2%, or max_s at the latest. Fixed waits are either too long in good light
        or too short in a dark room; the brightness tells."""
        t0, frame, last, steady = time.monotonic(), None, None, 0
        while True:
            ok, f = cap.read()
            now = time.monotonic() - t0
            if ok and f is not None:
                frame = f
                level = float(f[::16, ::16].mean())
                if last is not None and level > 8 and abs(level - last) <= 0.02 * max(last, 1.0):
                    steady += 1
                else:
                    steady = 0
                last = level
                if steady >= 2 or now >= max_s:
                    return frame
            elif now > max_s + 3:
                if frame is None:
                    raise CameraError("the camera returned no picture")
                return frame

    def close(self):
        with self._lock:
            if self._cap is not None:
                self._cap.release()
                self._cap = None
