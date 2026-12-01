#pragma once
#include "../isce2_s1_native.h"
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef int (*s1_icu_cancel_fn)(void *userdata);

typedef struct s1_icu_config {
    uint32_t struct_size;
    uint32_t abi_version;
    int32_t num_trees;
    int32_t max_branch_length;
    float pixel_spacing_ratio;
    float minimum_coherence;
    uint32_t minimum_component_pixels;
    uint32_t seed;
    uint64_t memory_limit_bytes;
} s1_icu_config;

typedef struct s1_icu_stats {
    uint64_t input_valid_pixels;
    uint64_t residue_count;
    uint64_t algorithm_residue_count;
    uint64_t branch_cut_pixels;
    uint64_t output_valid_pixels;
    uint64_t component_count;
    uint64_t inconsistent_edges;
} s1_icu_stats;

S1_API const char *s1_icu_version(void);

/* All buffers are row-major and owned by the caller. No allocation crosses ABI.
 * Phase is wrapped radians, coherence in [0,1], valid is one byte per pixel.
 * Invalid output is NaN/component 0. Branch-cut pixels are explicitly excluded.
 * Calls are re-entrant; cancellation runs synchronously on this call's thread.
 * Status: 0 success, 1 invalid argument, 2 cancelled, 3 resource limit,
 * 4 algorithm/invariant error, 5 empty admitted output. On nonzero status the
 * caller must discard all outputs. Exceptions never cross the C boundary.
 */
S1_API int s1_icu_unwrap(int64_t height, int64_t width,
    const float *phase, const float *coherence, const uint8_t *valid,
    const s1_icu_config *config, float *unwrapped, uint32_t *components,
    uint8_t *branch_cuts, s1_icu_stats *stats,
    s1_icu_cancel_fn cancelled, void *userdata, char *error, uint64_t error_size);

#ifdef __cplusplus
}
#endif
