# Compile through ccache when it is installed, so a fresh or reconfigured build tree
# (a gate slot, a CI runner, a second checkout) reuses object files instead of
# recompiling the engine. Included after project() by core/ and host/.
#
# Left alone when:
#   - the caller chose a launcher (-DCMAKE_CXX_COMPILER_LAUNCHER=..., or the
#     CMAKE_CXX_COMPILER_LAUNCHER environment variable); an empty value opts out;
#   - the compiler already is ccache, as with Fedora's /usr/lib64/ccache on PATH;
#   - the target is Emscripten: emcc is a driver script, so a cache wraps the clang
#     it runs through EM_COMPILER_WRAPPER instead.
#
# MSVC: ccache cannot cache /Zi (a PDB shared between compiles); use /Z7, which keeps the
# debug info in each object and still gives the linker's /DEBUG a complete PDB.
if(DEFINED CMAKE_CXX_COMPILER_LAUNCHER OR EMSCRIPTEN)
  return()
endif()
get_filename_component(_chudware_cxx_real "${CMAKE_CXX_COMPILER}" REALPATH)
get_filename_component(_chudware_cxx_name "${_chudware_cxx_real}" NAME_WE)
if(_chudware_cxx_name STREQUAL "ccache")
  return()
endif()
find_program(CHUDWARE_CCACHE ccache)
if(CHUDWARE_CCACHE)
  set(CMAKE_C_COMPILER_LAUNCHER "${CHUDWARE_CCACHE}")
  set(CMAKE_CXX_COMPILER_LAUNCHER "${CHUDWARE_CCACHE}")
  message(STATUS "Compiler cache: ${CHUDWARE_CCACHE}")
endif()
