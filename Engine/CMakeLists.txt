cmake_minimum_required(VERSION 3.22)
project(AWAIEngine LANGUAGES C CXX)

# The caller provides the checkout at bbad387cf9a58ed19722e3a14ea7bdf35331f067.
if(NOT EXISTS "${LLAMA_SOURCE_DIR}/include/llama.h")
    message(FATAL_ERROR "Set LLAMA_SOURCE_DIR to the pinned llama.cpp source tree")
endif()
get_filename_component(LLAMA_SOURCE_DIR "${LLAMA_SOURCE_DIR}" ABSOLUTE)
foreach(feature IN ITEMS BUILD_SHARED_LIBS GGML_NATIVE GGML_OPENMP GGML_METAL
        GGML_ACCELERATE GGML_BLAS GGML_CPU_REPACK GGML_BACKEND_DL GGML_LLAMAFILE
        GGML_CPU_ALL_VARIANTS GGML_CPU_KLEIDIAI LLAMA_BUILD_MTMD
        LLAMA_BUILD_APP LLAMA_BUILD_COMMON LLAMA_BUILD_TESTS LLAMA_BUILD_TOOLS
        LLAMA_BUILD_EXAMPLES LLAMA_BUILD_SERVER LLAMA_OPENSSL LLAMA_SUBPROCESS)
    set(${feature} OFF CACHE BOOL "" FORCE)
endforeach()
set(GGML_CPU ON CACHE BOOL "" FORCE)
set(GGML_CPU_ARM_ARCH "" CACHE STRING "Only use ISA options verified on the target watch")
if(NOT CMAKE_ARCHIVE_OUTPUT_DIRECTORY)
    set(CMAKE_ARCHIVE_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/lib")
endif()
get_filename_component(output "${CMAKE_ARCHIVE_OUTPUT_DIRECTORY}" ABSOLUTE)
if(CMAKE_SYSTEM_NAME STREQUAL "watchOS")
    # ggml-backend.cpp uses sys/sysctl.h. Apple SDKs only expose its BSD
    # typedefs when _DARWIN_C_SOURCE overrides ggml's strict POSIX profile.
    add_compile_definitions(_DARWIN_C_SOURCE=1)
    add_compile_options(-include sys/types.h)
endif()
add_subdirectory("${LLAMA_SOURCE_DIR}" llama EXCLUDE_FROM_ALL)
add_library(awaiengine STATIC awai_engine.cpp)
target_compile_features(awaiengine PRIVATE cxx_std_17)
target_include_directories(awaiengine PUBLIC include)
target_link_libraries(awaiengine PRIVATE llama)
foreach(lib IN ITEMS awaiengine llama ggml ggml-base ggml-cpu)
    set_target_properties(${lib} PROPERTIES ARCHIVE_OUTPUT_DIRECTORY "${output}"
        ARCHIVE_OUTPUT_DIRECTORY_RELEASE "${output}" ARCHIVE_OUTPUT_DIRECTORY_DEBUG "${output}")
endforeach()
