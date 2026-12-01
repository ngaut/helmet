#!/usr/bin/env python3
"""Make the badge's 16 px Chinese font, and the list of what it draws, from Noto Sans SC.

    python3 firmware/ear-voice/tools/gen_zh16.py NotoSansSC-Regular.otf

The font (Noto Sans SC Regular, SIL OFL 1.1: github.com/notofonts/noto-cjk, Sans/SubsetOTF/SC) is
not kept in the repository. Needs node with lv_font_conv 1.5.3 (npx fetches it).

What the badge draws at 16 px (ui_helloapp.c, zh16()): the platform's si_yuan_black_icon_16 (ASCII
and some UI characters) first, then this font: the 3500 common characters of the General Standard
Chinese Characters table (zh_common_3500.txt), the Wi-Fi setup font's 1052 and common punctuation,
less what si_yuan already has. Writes:

    firmware/ear-voice/main/fonts/badge_zh16.c     the LVGL font (4 bpp, like the platform's)
    server/jarvis/data/badge_builtin16.txt         every non-ASCII character the badge draws at 16 px
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
FW = ROOT / "firmware" / "ear-voice"
PUNCT = "，。、；：？！“”‘’（）《》【】—…·「」『』～￥％＋－×÷＝＜＞°"


def chars_of(c_file):
    """The characters an lv_font_conv font has (its glyph comments: /* U+4E00 "一" */)."""
    return {chr(int(x, 16)) for x in re.findall(r"/\* U\+([0-9A-F]{4,5}) ", c_file.read_text(encoding="utf-8"))}


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    font = Path(sys.argv[1]).resolve()
    common = "".join(l.strip() for l in (FW / "tools" / "zh_common_3500.txt").read_text(encoding="utf-8").splitlines()
                     if l.strip() and not l.startswith("#"))
    platform = chars_of(FW / "components" / "sdgoods_board" / "fonts" / "si_yuan_black_icon_16.c")
    wifi = chars_of(FW / "components" / "sugarat_wifi_ui" / "sugarat_wifi_font_16.c")
    want = (set(common) | {c for c in wifi if ord(c) > 0x7e} | set(PUNCT)) - platform
    out = FW / "main" / "fonts" / "badge_zh16.c"
    out.parent.mkdir(exist_ok=True)
    symbols = "".join(sorted(want))
    subprocess.run(["npx", "--yes", "lv_font_conv@1.5.3", "--font", str(font), "--size", "16", "--bpp", "4",
                    "--format", "lvgl", "--no-compress", "--no-prefilter", "--symbols", symbols,
                    "--lv-font-name", "badge_zh16", "--lv-include", "lvgl.h", "-o", str(out)], check=True)
    text = out.read_text(encoding="utf-8")
    head = ("/* The badge's 16 px Chinese font: made by firmware/ear-voice/tools/gen_zh16.py (do not edit).\n"
            " * Glyphs: Noto Sans SC Regular, Copyright (c) 2014-2021 Adobe (http://www.adobe.com/), with\n"
            " * Reserved Font Name 'Source'; SIL Open Font License 1.1 (firmware/common/sdgoods_board/fonts/OFL.txt). */\n")
    text = re.sub(r"--symbols \S+", f"--symbols <{len(want)} characters: see gen_zh16.py>", text)
    text = text.replace(str(font), font.name).replace(str(out), str(out.relative_to(ROOT)))
    out.write_text(head + text, encoding="utf-8")
    got = chars_of(out)
    missing = want - got
    if missing:
        sys.exit(f"the font has no glyph for {''.join(sorted(missing))}")
    draws = sorted(c for c in got | platform if ord(c) > 0x7e)
    (ROOT / "server" / "jarvis" / "data" / "badge_builtin16.txt").write_text("".join(draws) + "\n", encoding="utf-8")
    print(f"{out.relative_to(ROOT)}: {len(got)} characters; the badge draws {len(draws)} at 16 px")


if __name__ == "__main__":
    main()
