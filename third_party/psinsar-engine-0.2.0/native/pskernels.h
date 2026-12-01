#ifndef PSINSAR_KERNELS_H
#define PSINSAR_KERNELS_H

#include <stdint.h>

#if defined(_WIN32)
#define PSKERNELS_API __declspec(dllimport)
#else
#define PSKERNELS_API
#endif
#ifdef __cplusplus
extern "C" {
#define PSKERNELS_NOEXCEPT noexcept
#else
#define PSKERNELS_NOEXCEPT
#endif

/* Version 1. All buffers belong to the caller and use row-major storage.
 * Phase is radians; sensitivity is radians/metre; height hypotheses metres.
 * valid must exclude the temporal reference column. Nonfinite samples are
 * omitted. Arrays have points*epochs elements; outputs have points elements.
 * The height grid must be symmetric, ordered, and contain zero at its centre.
 * The function neither retains pointers nor allocates persistent state.
 * Returns 0 on success, 1 invalid arguments, 2 allocation/other exception.
 */
PSKERNELS_API uint32_t pskernels_abi_version(void) PSKERNELS_NOEXCEPT;
PSKERNELS_API int32_t pskernels_grid_fit(
    const double* phase, const double* sensitivity, const uint8_t* valid,
    int64_t points, int64_t epochs, const double* heights, int64_t hypotheses,
    int64_t min_observations, double* output_height, double* output_coherence,
    double* output_offset, int64_t* output_counts, uint8_t* output_identifiable,
    uint8_t* output_boundary
) PSKERNELS_NOEXCEPT;

#ifdef __cplusplus
}
#endif
#undef PSKERNELS_NOEXCEPT
#undef PSKERNELS_API
#endif
