#pragma once
#include <stdint.h>

#if defined(_WIN32)
#  if defined(ISCE2_S1_BUILD)
#    define S1_API __declspec(dllexport)
#  else
#    define S1_API __declspec(dllimport)
#  endif
#else
#  define S1_API __attribute__((visibility("default")))
#endif

#ifdef __cplusplus
extern "C" {
#endif

/* Every length is int64, all arrays C contiguous. No allocation crosses the ABI.
 * complex64 is represented by interleaved real and imaginary float32 values.
 * Return 0 for success, 1 for invalid arguments, 2 for invalid orbit, 3 for an
 * out-of-coverage query. Invalid resampling coordinates produce NaN + mask 0.
 */
S1_API const char *s1_native_version(void);
S1_API int s1_orbit_interpolate(int64_t n, const double *times,
    const double *positions, const double *velocities, int64_t m,
    const double *queries, double *out_positions, double *out_velocities);
S1_API int s1_resample_complex(int64_t height, int64_t width, const float *source,
    const uint8_t *valid, int64_t count, const double *rows, const double *cols,
    const double *doppler_radians_per_line, int32_t half_width,
    float *output, uint8_t *output_valid);

#ifdef __cplusplus
}
#endif
