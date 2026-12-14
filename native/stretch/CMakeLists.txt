cmake_minimum_required(VERSION 3.16)
project(zapada_stretch LANGUAGES CXX)

# Signalsmith Stretch 1.4.0 and Signalsmith Linear 0.6.6 (both MIT, header only), vendored next to this file.
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_VISIBILITY_PRESET hidden)
if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release)
endif()

add_library(zapada-stretch SHARED zapada_stretch.cpp)
target_include_directories(zapada-stretch PRIVATE
  ${CMAKE_CURRENT_SOURCE_DIR}/signalsmith-stretch/include
  ${CMAKE_CURRENT_SOURCE_DIR}/signalsmith-linear/include)
if(WIN32)
  # zapada-stretch.dll, without the lib prefix MinGW would add.
  set_target_properties(zapada-stretch PROPERTIES PREFIX "")
endif()
if(MSVC)
  target_compile_options(zapada-stretch PRIVATE /O2 /EHsc)
  set_property(TARGET zapada-stretch PROPERTY MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")
else()
  target_compile_options(zapada-stretch PRIVATE -O3)
  if(NOT APPLE)
    target_link_options(zapada-stretch PRIVATE -static-libstdc++ -static-libgcc)
  endif()
  if(WIN32)
    # MinGW (not MSVC here). Python 3.8+ does not search PATH for the dependencies of a DLL, so a
    # DLL that needs libwinpthread-1.dll fails to load. -static links winpthread in and leaves only
    # Windows system DLLs as dependencies.
    target_link_options(zapada-stretch PRIVATE -static)
  endif()
endif()

install(TARGETS zapada-stretch LIBRARY DESTINATION lib RUNTIME DESTINATION lib)
