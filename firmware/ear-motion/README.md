# Ear-badge motion firmware

Turns the right-ear Sugarat badge (ESP32-S3, QMI8658 IMU) into the head tracker for the
"Helmet Motion" browser extension. The browser connects to the badge directly over Bluetooth;
no server, phone or earbuds are involved. The BLE service is specified in
`../../protocol/PROTOCOL.md`.

## What it does

- Reads the IMU at 100 Hz (`sugarat_imu` component), remaps the badge axes to the head frame
  (x right, y forward, z up) and fuses gyro + accelerometer with a Mahony filter.
- Streams the 22-byte pose packet at 50 Hz to a subscribed browser, and nod / shake gestures.
- Long press on the screen = recenter (gesture 3: the browser takes the current pose as straight ahead).
- Screen: a pair of animated robot eyes (`../common/badge_face/ui_face.c`, shared with ear-voice) that blink, glance around and
  show the state: sleepy while waiting for the browser, awake and following the head while
  streaming, happy on a nod or when the browser connects, angry on a shake, surprised on
  recenter, sad with a red caption if the IMU fails. A short caption appears for a few seconds
  when the state changes; a small dot at the bottom shows the link (cyan streaming, amber waiting).
  The expressions use the names of Jarvis's `badge_face` tool, so the combined badge firmware can
  reuse the face.
- Advertises as "Helmet Motion R" with the motion service UUID, so the browser's device picker
  only lists the badge.
- Side lighting: shows the Sugarat Reactor's side art instead of the eyes while the visor is
  closed (it glows as the visor closes and fades out as it opens). The frames come over ESP-NOW
  from the left badge, or from a reactor controller when there is one (`../common/helmet_light`).
  This badge joins no Wi-Fi network: Wi-Fi runs only to listen. It searches the channels
  (0.62 s each, channel 6 first) until it hears a sender and stays on that channel while the
  frames keep coming. Turn it off in `idf.py menuconfig` → Helmet ear motion → side lighting.

Yaw has no absolute reference (no magnetometer) and drifts slowly; pitch and roll are held by
gravity. While the head is still, the gyro is not integrated, so yaw does not creep at rest.
Recenter when the game's "straight ahead" wanders.

## Mounting assumption

The axis map assumes the screen faces outward and its top edge points up. Check it once on the
badge itself: nod down and the dot must move down; tilt the right ear toward the shoulder and the
dot must move right. If the badge sits rotated in the helmet, change the map in
`firmware/common/motion/motion_fusion.h` (`MOTION_MOUNT_RIGHT_EAR`), or pick the left-ear build in
`idf.py menuconfig` → Helmet ear motion.

## Build

ESP-IDF 5.5.4, target esp32s3 (pinned by the Sugarat kit 0.3.7 this project was made from):

```sh
idf.py build
```

`dist/` holds the images from the last cloud build (see `dist/SHA256SUMS`). The partition table
is the kit's unchanged single-app table; the app is one image, `helmet_ear_motion.bin`.

Fusion, gestures and the packet format also build and run on a PC:

```sh
cc -O2 -Imain -I../common/motion tests/host_test.c ../common/motion/motion_fusion.c ../common/motion/motion_gesture.c main/motion_packet.c -lm -o /tmp/host_test
/tmp/host_test > /tmp/ht.txt && python3 tests/check_packets.py /tmp/ht.txt
```

The badge screen also renders on a PC: `tests/preview/build.sh` builds the project's LVGL 8.3
with the device's LVGL settings plus the real `ui_helloapp.c` / `ui_face.c`, drives them with a
scripted session, and `tests/preview/make_preview.py` writes `docs/badge_face_states.png` and
`docs/badge_face.gif`:

```sh
tests/preview/build.sh && /tmp/badge_preview /tmp/frames.raw /tmp/marks.txt
python3 tests/preview/make_preview.py /tmp/frames.raw /tmp/marks.txt docs
```

![Badge face states](docs/badge_face_states.png)

The host test simulates head poses and gestures as the right-ear badge would sense them and
decodes the packets with the same maths as the extension.

## Flash (on the Mac)

1. Plug the badge in with a USB data cable.
2. Double-click `7-badge-inspect.command` in the repository root. It only reads: chip, flash
   size, partition table and the installed app (opening the port restarts the badge).
3. Double-click `8-badge-flash.command`. It shows exactly what it will write, asks you to type
   `yes`, saves a full private backup to `logs/backups/` and then writes and verifies.
   On a badge with the multi-app launcher it also asks you to type `replace launcher`, because
   a full write replaces the launcher; the app data partition is never written.

This firmware makes the badge a dedicated head tracker with its own face; it does not take face
commands from Jarvis or record audio yet. Those belong in the combined badge firmware later.

## Memory

BLE uses the NimBLE host with its memory in PSRAM. The static internal RAM cost of the
controller is about 20 KiB (`idf.py size-components`). It starts after LVGL and audio, so the
display pipeline gets its internal DMA buffers first, as the kit requires.

Wi-Fi (for the side lighting) starts last, with its buffers in PSRAM, no Wi-Fi IRAM
optimizations and 6 static RX buffers; Bluetooth and Wi-Fi share the radio through the IDF's
coexistence. Static internal RAM is 77 % with it and 71 % without it (about 21 KB more). The badge logs the free internal RAM and the
largest DMA block after start: check them on the first boot. If the lighting fails to start, the
badge keeps working without it.

## Verification status

| Stage | Status |
| --- | --- |
| Build (ESP-IDF 5.5.4, esp32s3) | passed, no warnings, image 3.2 MB (1.75 MB lighting art) |
| Side lighting logic on a PC (`../common/helmet_light/tests/run.sh`) | passed |
| Bluetooth pose stream with Wi-Fi listening at the same time | not verified on hardware |
| Screen rendered on a PC (same LVGL, settings and UI code; 32 KiB LVGL heap peaks at 16%) | passed, see docs/ |
| Host test: fusion, gestures, packets decoded like the extension | passed |
| Write and verify on the badge | not done yet |
| Boot, screen on the real panel, animation smoothness, long press | not verified on hardware |
| BLE link to Chrome on the Mac, pose and gestures in a game | not verified on hardware |
| IMU axis signs on the real mounting | not verified on hardware |
