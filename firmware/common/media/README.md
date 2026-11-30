Media for badge apps (firmware/common/badge_script: gfx.image).

- media_image.c/.h: pictures, JPEG (baseline) or the badge's sprite format (RGB565 + alpha).
- media_sound.c/.h: sounds, WAV with IMA ADPCM or 16-bit PCM (mono, 16 kHz), and the mixer that
  plays up to four of them (sound.play). Our own code (the IMA ADPCM tables are the standard's).
- tjpgd.c, tjpgd.h, tjpgdcnf.h: TJpgDec R0.03, (C) ChaN 2021, as carried in Bodmer's TJpg_Decoder
  (it adds a byte-swap flag, left off here). ChaN's terms (in tjpgd.c): free for any use, the
  copyright notice kept with the source. Our changes, only in tjpgdcnf.h: JD_FASTDECODE 1 and
  jd_prepare / jd_decomp renamed (media_jd_*) so the ESP32-S3 ROM's older copy is never linked
  in their place.
