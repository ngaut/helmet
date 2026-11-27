#!/bin/bash
# Opens Chrome's extensions page and shows the extension folder in Finder.
# Then: turn on "Developer mode" (top right) and drag the highlighted "extension" folder onto the page.
cd "$(dirname "$0")"
open -a "Google Chrome" "chrome://extensions" 2>/dev/null || open -a "Google Chrome"
open -R "$PWD/extension"
echo
echo "In Chrome's extensions page:"
echo "  1. Turn on 'Developer mode' (top right)."
echo "  2. Drag the highlighted 'extension' folder from Finder onto the page."
echo "Then open https://orb.enclavegames.com/ (enabled out of the box)."
echo
echo "(you can close this window)"
