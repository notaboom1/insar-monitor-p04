// Independent wrapped DEM-search kernel. C ABI version 1.
// No external numerical libraries, OpenMP, subprocesses, or retained buffers.
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <vector>

#if defined(_WIN32)
#define PS_EXPORT __declspec(dllexport)
#else
#define PS_EXPORT __attribute__((visibility("default")))
#endif

extern "C" {
PS_EXPORT std::uint32_t pskernels_abi_version() noexcept { return 1; }

// Return values: 0 success, 1 invalid arguments, 2 allocation/other exception.
// Matrices are row-major. Every buffer is owned by the caller.
PS_EXPORT std::int32_t pskernels_grid_fit(
    const double* phase, const double* sensitivity, const std::uint8_t* valid,
    const std::int64_t points, const std::int64_t epochs,
    const double* heights, const std::int64_t hypotheses,
    const std::int64_t min_observations,
    double* output_height, double* output_coherence, double* output_offset,
    std::int64_t* output_counts, std::uint8_t* output_identifiable,
    std::uint8_t* output_boundary
) noexcept {
    if (points < 0 || epochs < 1 || hypotheses < 1 || min_observations < 3 ||
        points > std::numeric_limits<std::int64_t>::max() / epochs) return 1;
    if (points == 0) return 0;
    if (!phase || !sensitivity || !valid || !heights || !output_height ||
        !output_coherence || !output_offset || !output_counts ||
        !output_identifiable || !output_boundary) return 1;
    if (hypotheses % 2 != 1 || heights[hypotheses / 2] != 0.0) return 1;
    for (std::int64_t h = 0; h < hypotheses; ++h) {
        if (!std::isfinite(heights[h]) || (h > 0 && heights[h] <= heights[h - 1])) return 1;
        const double tolerance = 1e-12 * std::max(1.0, std::abs(heights[h]));
        if (std::abs(heights[h] + heights[hypotheses - h - 1]) > tolerance) return 1;
    }
    try {
        std::vector<double> g, re, im;
        g.reserve(static_cast<std::size_t>(epochs));
        re.reserve(static_cast<std::size_t>(epochs));
        im.reserve(static_cast<std::size_t>(epochs));
        const double nan = std::numeric_limits<double>::quiet_NaN();
        for (std::int64_t p = 0; p < points; ++p) {
            g.clear(); re.clear(); im.clear();
            double sum_g = 0.0;
            for (std::int64_t t = 0; t < epochs; ++t) {
                const auto k = p * epochs + t;
                if (valid[k] && std::isfinite(phase[k]) && std::isfinite(sensitivity[k])) {
                    g.push_back(sensitivity[k]);
                    re.push_back(std::cos(phase[k]));
                    im.push_back(std::sin(phase[k]));
                    sum_g += sensitivity[k];
                }
            }
            const auto count = static_cast<std::int64_t>(g.size());
            output_counts[p] = count;
            output_height[p] = output_coherence[p] = output_offset[p] = nan;
            output_identifiable[p] = output_boundary[p] = 0;
            if (count < min_observations) continue;
            const double mean_g = sum_g / static_cast<double>(count);
            double ss_g = 0.0;
            for (const auto value : g) {
                const auto difference = value - mean_g;
                ss_g += difference * difference;
            }
            const bool identifiable = std::sqrt(ss_g / static_cast<double>(count)) > 1e-12 && hypotheses > 1;
            std::int64_t best = hypotheses / 2;
            double best_magnitude = -1.0, best_real = 0.0, best_imag = 0.0;
            const auto start = identifiable ? 0 : best;
            const auto stop = identifiable ? hypotheses : best + 1;
            for (std::int64_t h = start; h < stop; ++h) {
                double real_sum = 0.0, imag_sum = 0.0;
                for (std::int64_t t = 0; t < count; ++t) {
                    const auto j = static_cast<std::size_t>(t);
                    const double angle = g[j] * heights[h];
                    const double cr = std::cos(angle), si = std::sin(angle);
                    real_sum += re[j] * cr + im[j] * si;
                    imag_sum += im[j] * cr - re[j] * si;
                }
                const double magnitude = std::hypot(real_sum, imag_sum);
                if (magnitude > best_magnitude) {
                    best = h; best_magnitude = magnitude;
                    best_real = real_sum; best_imag = imag_sum;
                }
            }
            output_height[p] = heights[best];
            output_coherence[p] = std::clamp(best_magnitude / static_cast<double>(count), 0.0, 1.0);
            output_offset[p] = std::atan2(best_imag, best_real);
            output_identifiable[p] = identifiable ? 1 : 0;
            output_boundary[p] = identifiable && (best == 0 || best == hypotheses - 1) ? 1 : 0;
        }
    } catch (...) { return 2; }
    return 0;
}
}
