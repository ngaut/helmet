# Lua 5.4.7, unmodified (README.md). The interpreter's own warnings are not ours to fix.
idf_component_register(
    SRCS "lapi.c" "lauxlib.c" "lbaselib.c" "lcode.c" "lcorolib.c" "lctype.c" "ldblib.c" "ldebug.c" "ldo.c"
         "ldump.c" "lfunc.c" "lgc.c" "linit.c" "liolib.c" "llex.c" "lmathlib.c" "lmem.c" "loadlib.c"
         "lobject.c" "lopcodes.c" "loslib.c" "lparser.c" "lstate.c" "lstring.c" "lstrlib.c" "ltable.c"
         "ltablib.c" "ltm.c" "lundump.c" "lutf8lib.c" "lvm.c" "lzio.c"
    INCLUDE_DIRS ".")
target_compile_options(${COMPONENT_LIB} PRIVATE -w -O2)
# C stack: the badge's tasks have 16 KB (the script runs on the screen's task and loads on the
# network task); 200 nested C calls (Lua's default) could overflow that.
target_compile_definitions(${COMPONENT_LIB} PUBLIC LUAI_MAXCCALLS=60)
