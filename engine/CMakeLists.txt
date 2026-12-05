cmake_minimum_required(VERSION 3.20)
project(tradecore_engine VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

option(TRADECORE_BUILD_TESTS "Build GoogleTest suite" ON)
option(TRADECORE_BUILD_BENCH "Build benchmark harness" ON)
option(TRADECORE_BUILD_PYTHON "Build pybind11 Python module" OFF)
set(TRADECORE_SANITIZE "" CACHE STRING "Sanitizer: '', 'address' (ASan+UBSan) or 'thread' (TSan)")

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "" FORCE)
endif()

if(TRADECORE_SANITIZE STREQUAL "address")
  add_compile_options(-fsanitize=address,undefined -fno-omit-frame-pointer)
  add_link_options(-fsanitize=address,undefined)
elseif(TRADECORE_SANITIZE STREQUAL "thread")
  add_compile_options(-fsanitize=thread -fno-omit-frame-pointer)
  add_link_options(-fsanitize=thread)
endif()

add_library(tradecore_core STATIC
  src/types.cpp
  src/order_book.cpp
  src/exchange.cpp)
target_include_directories(tradecore_core PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)
set_target_properties(tradecore_core PROPERTIES POSITION_INDEPENDENT_CODE ON)
target_compile_options(tradecore_core PRIVATE -Wall -Wextra -Wpedantic -Wconversion -Wshadow)
find_package(Threads REQUIRED)
target_link_libraries(tradecore_core PUBLIC Threads::Threads)

if(TRADECORE_BUILD_TESTS)
  # Prefer a system GoogleTest (apt: libgtest-dev); otherwise fetch it.
  find_package(GTest 1.11 QUIET)
  if(NOT GTest_FOUND)
    include(FetchContent)
    set(INSTALL_GTEST OFF CACHE BOOL "" FORCE)
    FetchContent_Declare(googletest
      GIT_REPOSITORY https://github.com/google/googletest.git
      GIT_TAG v1.15.2
      GIT_SHALLOW TRUE)
    FetchContent_MakeAvailable(googletest)
  endif()
  enable_testing()
  add_executable(tradecore_tests
    tests/order_book_test.cpp
    tests/reference_model_test.cpp
    tests/exchange_test.cpp
    tests/concurrency_test.cpp
    tests/object_pool_test.cpp)
  target_link_libraries(tradecore_tests PRIVATE tradecore_core GTest::gtest_main)
  include(GoogleTest)
  gtest_discover_tests(tradecore_tests DISCOVERY_TIMEOUT 60)
endif()

if(TRADECORE_BUILD_BENCH)
  add_executable(tradecore_bench bench/engine_bench.cpp)
  target_link_libraries(tradecore_bench PRIVATE tradecore_core)
endif()

if(TRADECORE_BUILD_PYTHON)
  find_package(Python 3.10 COMPONENTS Interpreter Development.Module REQUIRED)
  find_package(pybind11 CONFIG REQUIRED)
  pybind11_add_module(tradecore_engine bindings/module.cpp)
  target_link_libraries(tradecore_engine PRIVATE tradecore_core)
  install(TARGETS tradecore_engine LIBRARY DESTINATION .)
endif()
