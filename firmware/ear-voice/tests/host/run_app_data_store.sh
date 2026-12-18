#!/bin/bash
# firmware/common/app_data_store/app_data_store.c's file store on a PC (AddressSanitizer), ESP-IDF and the platform stubbed.
set -eo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; FW="$HERE/../.."
cc -std=gnu11 -O1 -g -Wall -Wextra -Wno-unused-parameter -Wno-unused-result -fsanitize=address,undefined \
  -I"$HERE/stub_ads" -I"$FW/../common/app_data_store" "$FW/../common/app_data_store/app_data_store.c" "$HERE/test_app_data_store.c" -o /tmp/test_app_data_store
/tmp/test_app_data_store | grep -v "^[IW] " | tail -1
