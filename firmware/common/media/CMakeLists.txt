# Pictures, sounds and videos for badge apps: plain C, also built on a PC by the
# badge_script tests and tests/host, and in the web simulator. TJpgDec: README.md.
idf_component_register(SRCS "media_image.c" "media_sound.c" "media_video.c" "tjpgd.c" INCLUDE_DIRS ".")
target_compile_options(${COMPONENT_LIB} PRIVATE -O2)
