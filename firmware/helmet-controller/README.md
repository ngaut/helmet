# Helmet controller (ESP32-C5)

The one controller inside the helmet, in the electronics pod next to the battery. It drives the
visor, watches the battery and switches the crown turret's 5 V.

- **Radio**: it answers the left ear badge on ESP-NOW with the visor receiver's protocol
  (`ear-voice/main/jarvis/jv_visor.h`), so the badge firmware is the same as with the receiver.
  Until it hears the badge it listens on channels 1-13 in turn (1 s each), then stays on the
  badge's (the home Wi-Fi's) channel while the badge's polls keep coming. It obeys one MAC only:
  the left badge's, written into the build by `build.sh` (private, not in git).
- **Servos**: the two STS3032 visor servos on one Feetech bus (UART at 1 Mbaud, TX and RX joined
  through 1 kΩ). It writes goal position and speed (a full travel in 10000 / speed ms, the
  receiver's unit: the badge opens at 12, about 0.85 s, and closes at 7, about 1.4 s) and reads
  both back every 10 ms: the visor counts as moving until both have arrived.
- **Blocked**: a servo pushing above 55 % of its torque for 150 ms means something is in the way.
  Closing, the visor goes back open (slowly); opening, it stops where it is.
- **Battery**: an ADC pin on a divider; below 3.4 V it starts no move (two stalled servos would
  brown the cell out). The badge's command then times out and Jarvis hears why.
- **Speed**: kept in NVS like the receiver kept it.
- **Turret power**: the turret's 5 V goes through a current-limited switch the controller turns on
  only once a turret sits on the mount (below, "The turret's power").

The logic is portable (`core/visor_ctl.c`, `core/sts_bus.c`, `core/turret_pwr.c`) and tested on a PC
(the visor drive against the badge's own visor client): `bash tests/run.sh`.

## Building

    . $IDF_PATH/export.sh                      # ESP-IDF 5.5.4
    firmware/helmet-controller/build.sh <left badge MAC>
    idf.py -C firmware/helmet-controller -p <port> flash monitor

Pins and the servos' closed / open positions are in `idf.py menuconfig`, "Helmet controller". The
pin defaults are the XIAO's (below). Set each servo's closed and open position by hand once (the
visor opens 46°, which is 271° of servo travel through the 5.89 gearing).

## Taking over from the visor receiver

The left badge sends its visor packets to one MAC, written into its image when it is flashed
(`local/hardware.json`, `"visor_receiver"`). So the swap is:

1. Build and flash the controller with the left badge's MAC (above). Its log prints its own:
   `helmet controller, STA MAC aa:bb:...`.
2. Put that MAC in `local/hardware.json` as `"visor_receiver"` (private, not in git) and flash
   the left badge again: `8-badge-flash.command`, left ear. Only the app is written.
3. Unplug the ESP32-C3 receiver. The badge's firmware and the protocol are the same.

## The board

**Seeed Studio XIAO ESP32-C5** (21 × 17.8 mm; ESP32-C5HR8, 8 MB flash, 8 MB PSRAM; U.FL antenna,
the antenna it comes with). Taped and tied into the electronics pod, which has room for far more.

| XIAO pin | Goes to |
| --- | --- |
| 5V | the boost board's 5 V, through a Schottky diode (so the XIAO's own USB-C, when plugged in for flashing, does not feed the boost board) |
| GND | common ground (battery −, boost, servos) |
| D4 (GPIO23) | servo bus, straight to the servos' data line |
| D5 (GPIO24) | the same line through 1 kΩ (we hear our own bytes back; `sts_bus.c` skips them) |
| D0 / A0 (GPIO1) | the battery + through 100 kΩ, with 100 kΩ to ground (half the cell voltage) |
| D1 (GPIO0) | the turret switch's EN, with 100 kΩ to ground (off while the XIAO boots or resets) |
| D8 (GPIO8) | the turret switch's FAULT (open drain), with 10 kΩ to 3V3 |
| D9 (GPIO9) | turret pogo pin 3 through 1 kΩ, with 100 kΩ to 3V3 on the XIAO side of the resistor |

The XIAO's own BAT pads stay empty: its charger would charge the cell from the boost board's
output, which comes from the same cell. D6 / D7 (UART0, where the boot ROM prints) are unused, and
so are D2 / D3 (strapping pins).

**Power** (off the shelf):
- 1S Li-ion / LiPo with protection, about 11 Wh (3000 mAh).
- Charger: a USB-C TP4056 board with the DW01 protection (1 A: about 3 h for 3000 mAh).
  Charge with the helmet switched off: the TP4056 does not share its output with a load.
- Boost: a TPS61088 board set to a fixed 5 V, at least 3 A (one without the QC fast-charge
  chip, which could raise the output to 9 or 12 V). Both visor servos stalled draw about 2 A;
  wire the 5 V rail with 22 AWG or thicker.
- A power switch between the battery and the boost board.

## The turret's power

The turret sits on three pogo pins on the crown: 5 V, ground, and pin 3, which is both how the
controller knows a turret is there and the helmet's half of the laser's two enables. Ground is the
middle pin, so sweat or a coin across the contacts meets ground before it reaches the GPIO.

    5 V rail ── TPS2553 IN          OUT ──┬── 1 µF to GND
                (0.1 µF + 10 µF to GND)   ├── 10 kΩ to GND
                                          └── pogo 1 (5 V)
                         EN    ← D1 (100 kΩ to GND)
                         FAULT → D8 (10 kΩ to 3V3)
                         ILIM  ── 16.9 kΩ 1 % to GND   (limit 1.43-1.61 A, 1.5 A typical)
    3V3 ── 100 kΩ ──┬── D9
                    └── 1 kΩ ──┬── pogo 3 ── turret: 10 kΩ to GND, and its laser gate
                               └── 3.3 V TVS diode (SOD-323, to solder by hand) to GND
    GND ─────────────────────── pogo 2

- **TI TPS2553DBV** (SOT-23-6 on a SOT-23 adapter, on the pod board): a current-limited load
  switch with soft start (about 1 ms rise) and a FAULT output that asserts 7.5 ms into an
  over-current. Its output stays off while EN is low; the 10 kΩ drains the contacts within a tenth
  of a second after it turns off.
- **Present**: pin 3 reads low (the turret's 10 kΩ against the helmet's 100 kΩ: 0.33 V) whether
  the turret is powered or not; an empty mount reads high, and so does a damp one (a film of sweat
  of 1 MΩ still reads 3 V).
- **What the controller does** (`core/turret_pwr.c`, every 10 ms): low for 200 ms (the magnets have
  pulled it home) → EN on. High for 30 ms → EN off. FAULT → off, on again after 2 s, three tries in
  a row, then off until the turret is taken off and put back (10 s on without a fault starts the
  count over). The battery under 3.5 V for a second → off: the visor gets the last of the cell (it
  stops at 3.4 V). A cell recovers about 0.1 V once the turret's load is gone, so it comes back on
  only at 3.8 V held for 2 s, in practice after charging; otherwise it would switch on and off.
- **The laser enable**: D9 driven high (3.0 V at the turret through the 1 kΩ / 10 kΩ) while the
  turret is on and a laser is allowed, back to an input for one tick every second to see the turret
  is still there; the turret's laser gate holds through that 10 ms with an RC (≥ 30 ms). No laser is
  built yet and nothing allows it: D9 only senses.
- **Current**: the turret is limited to 1.5 A. Both visor servos stalled draw about 2 A; the turret
  holds its servos still while the visor moves (the left badge's visor status), so the boost
  board's 3 A covers the two. Both turret servos stalled at once, with the camera running, would
  pass 1.5 A: the switch then cuts the turret and it boots again 2 s later (the hub's clutch
  slips at 0.3 N·m, below the yaw servo's stall, so this takes a jammed pitch as well). To be
  measured on the bench.
- **Wire**: 22 AWG for 5 V and ground, 28 AWG for pin 3, 260 mm from the contact block in the crown
  window, along the inside of the shell beside the turret well, to the pod's floor opening
  (`cad/check_hardware.py` checks the block and the route).

