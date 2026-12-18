# Helmet controller (ESP32-C5)

The one controller inside the helmet, in the electronics pod next to the battery. It drives the
visor and watches the battery; that is its whole job.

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

The logic is portable (`core/visor_ctl.c`, `core/sts_bus.c`) and tested on a PC against the badge's
own visor client: `bash tests/run.sh`.

## Building

    . $IDF_PATH/export.sh                      # ESP-IDF 5.5.4
    firmware/helmet-controller/build.sh <left badge MAC>
    idf.py -C firmware/helmet-controller -p <port> flash monitor

Pins and the servos' closed / open positions are in `idf.py menuconfig`, "Helmet controller". The
pin defaults are the XIAO's (below). Set each servo's closed and open position by hand once (the
visor opens 46°, which is 271° of servo travel through the 5.89 gearing).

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

The XIAO's own BAT pads stay empty: its charger would charge the cell from the boost board's
output, which comes from the same cell. D6 / D7 (UART0, where the boot ROM prints) are unused.

**Power** (off the shelf):
- 1S Li-ion / LiPo with protection, about 11 Wh (3000 mAh).
- Charger: a USB-C TP4056 board with the DW01 protection (1 A: about 3 h for 3000 mAh).
  Charge with the helmet switched off: the TP4056 does not share its output with a load.
- Boost: a TPS61088 board set to a fixed 5 V, at least 3 A (one without the QC fast-charge
  chip, which could raise the output to 9 or 12 V). Both visor servos stalled draw about 2 A;
  wire the 5 V rail with 22 AWG or thicker.
- A power switch between the battery and the boost board.
