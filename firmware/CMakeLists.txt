cmake_minimum_required(VERSION 3.16)
set(EXTRA_COMPONENT_DIRS "${CMAKE_CURRENT_LIST_DIR}/managed_components/espressif__esp_codec_dev")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(m31_full)
