cmake_minimum_required(VERSION 3.20)
project(AWAICore VERSION 0.1.0 LANGUAGES C CXX)

if(APPLE)
  set(_default_shared OFF)
else()
  set(_default_shared ON)
endif()
option(BUILD_SHARED_LIBS "Build a shared awaicore" ${_default_shared})

# Use only the verified archive. The SQLite implementation is part of
# sqlite_embed.c and must never be listed as another compilation unit.
set(_archive "${CMAKE_CURRENT_BINARY_DIR}/sqlite-amalgamation-3550000.zip")
set(_sha "c3408626159420e3096ff78825648787eb92e3e1250ecbae1ea096cfeb1fd782")
set(_url "https://sqlite.org/2026/sqlite-amalgamation-3550000.zip")
if(EXISTS "${_archive}")
  file(SHA256 "${_archive}" _hash)
endif()
if(NOT _hash STREQUAL _sha)
  file(DOWNLOAD "${_url}" "${_archive}" EXPECTED_HASH "SHA256=${_sha}"
       TLS_VERIFY ON TIMEOUT 180)
endif()
file(ARCHIVE_EXTRACT INPUT "${_archive}" DESTINATION "${CMAKE_CURRENT_BINARY_DIR}"
     PATTERNS sqlite-amalgamation-3550000/sqlite3.c)

add_library(awaicore src/awai_core.cpp src/solvers.cpp src/balance.cpp src/sqlite_embed.c)
target_include_directories(awaicore PUBLIC include PRIVATE
  "${CMAKE_CURRENT_BINARY_DIR}/sqlite-amalgamation-3550000")
target_compile_features(awaicore PRIVATE c_std_11 cxx_std_17)
set_target_properties(awaicore PROPERTIES C_VISIBILITY_PRESET hidden
  CXX_VISIBILITY_PRESET hidden VISIBILITY_INLINES_HIDDEN YES)
target_compile_definitions(awaicore PRIVATE AWAI_IMPLEMENTATION)
if(BUILD_SHARED_LIBS)
  target_compile_definitions(awaicore PUBLIC AWAI_SHARED)
endif()
if(MSVC)
  target_compile_options(awaicore PRIVATE /utf-8)
endif()
if(NOT WIN32)
  find_package(Threads REQUIRED)
  target_link_libraries(awaicore PRIVATE Threads::Threads)
endif()

include(CTest)
if(BUILD_TESTING AND NOT CMAKE_CROSSCOMPILING)
  add_executable(awaicore_tests tests/core_tests.c)
  target_link_libraries(awaicore_tests PRIVATE awaicore)
  set_property(TARGET awaicore_tests PROPERTY LINKER_LANGUAGE CXX)
  if(MSVC)
    target_compile_options(awaicore_tests PRIVATE /utf-8)
  endif()
  add_test(NAME core COMMAND awaicore_tests)
endif()
