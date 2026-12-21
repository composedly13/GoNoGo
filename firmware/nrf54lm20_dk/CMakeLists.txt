cmake_minimum_required(VERSION 3.20.0)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(gonogo_nordic_link)
target_sources(app PRIVATE src/main.c src/link_core.c
    src/n5_axon.c
    common/link_crc16.c common/base_core.c)
target_include_directories(app PRIVATE src common)
target_compile_options(app PRIVATE -Wall -Wextra -Werror)
target_link_libraries(app PRIVATE m)
