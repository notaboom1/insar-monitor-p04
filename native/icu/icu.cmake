# Included by the main native CMake target. No additional runtime dependencies.
target_sources(isce2_s1_native PRIVATE
    ${CMAKE_CURRENT_LIST_DIR}/isce2_s1_icu.cpp
    ${CMAKE_CURRENT_LIST_DIR}/src/Grass.cpp
    ${CMAKE_CURRENT_LIST_DIR}/src/Neutron.cpp
    ${CMAKE_CURRENT_LIST_DIR}/src/PhaseGrad.cpp
    ${CMAKE_CURRENT_LIST_DIR}/src/Residue.cpp
    ${CMAKE_CURRENT_LIST_DIR}/src/Tree.cpp)
# Exception handling is confined to this DLL and translated to C status codes.
if(MSVC)
    target_compile_options(isce2_s1_native PRIVATE /EHsc)
endif()
install(FILES ${CMAKE_CURRENT_LIST_DIR}/isce2_s1_icu.h DESTINATION include/icu)
