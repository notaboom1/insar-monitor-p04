/* In-process C ABI for the Apache-2.0 ISCE3 ICU branch-cut implementation.
 * Pinned algorithm provenance and port changes: native/icu/UPSTREAM.md.
 * New adapter code: Apache-2.0, same license as this package.
 */
#include "isce2_s1_icu.h"
#include "src/ICU.h"
#include <cstdio>
#include <limits>
#include <new>
#include <string>

namespace {
using namespace isce3::unwrap::icu;
constexpr double TWO_PI = 6.283185307179586476925286766559005768;

void set_error(char *buffer, uint64_t size, const char *message) noexcept {
    if (buffer && size > 0 && size <= std::numeric_limits<size_t>::max()) {
        std::snprintf(buffer, static_cast<size_t>(size), "%s", message);
    }
}

void validate(int64_t height, int64_t width, const s1_icu_config &cfg) {
    if (height < 2 || width < 2 || height > INT32_MAX || width > INT32_MAX ||
        height > INT32_MAX / width) {
        throw std::invalid_argument("ICU requires a 2D raster with each dimension >= 2 and at most INT32_MAX pixels");
    }
    if (cfg.struct_size != sizeof(s1_icu_config) || cfg.abi_version != 1 ||
        cfg.num_trees < 1 || cfg.num_trees > 64 ||
        cfg.max_branch_length < 1 || cfg.max_branch_length > 256 ||
        !std::isfinite(cfg.pixel_spacing_ratio) || cfg.pixel_spacing_ratio < 1.f/64.f || cfg.pixel_spacing_ratio > 64.f ||
        !std::isfinite(cfg.minimum_coherence) || cfg.minimum_coherence < 0.f || cfg.minimum_coherence > 1.f ||
        cfg.minimum_component_pixels < 1 || cfg.memory_limit_bytes == 0) {
        throw std::invalid_argument("Invalid ICU ABI/configuration or unsupported resource bound");
    }
    const uint64_t pixels = uint64_t(height) * uint64_t(width);
    const uint64_t side = 2 * uint64_t(cfg.max_branch_length) + 1;
    const uint64_t required = 192 * pixels + 32 * side * side + 1048576;
    if (required > cfg.memory_limit_bytes) {
        throw std::length_error("ICU conservative native working-memory estimate exceeds the configured budget");
    }
}

template<class Callback>
void neighbours(size_t i, size_t height, size_t width, Callback visit) {
    const size_t y = i / width, x = i % width;
    if (x + 1 < width) { visit(i + 1); }
    if (y > 0) { visit(i - width); }
    if (x > 0) { visit(i - 1); }
    if (y + 1 < height) { visit(i + width); }
}

int run(size_t height, size_t width, const float *input_phase,
        const float *input_coherence, const uint8_t *valid,
        const s1_icu_config &cfg, float *out, uint32_t *labels,
        uint8_t *cuts, s1_icu_stats &stats) {
    const size_t n = height * width;
    const float nan = std::numeric_limits<float>::quiet_NaN();
    std::fill(out, out + n, nan);
    std::fill(labels, labels + n, 0);
    std::fill(cuts, cuts + n, 0);
    std::vector<float> phase(n), coherence(n), raw_unwrapped(n);
    std::vector<uint32_t> raw_labels(n);
    auto charge = std::make_unique<signed char[]>(n);
    auto neutrons = std::make_unique<bool[]>(n);
    auto tree = std::make_unique<bool[]>(n);
    auto current = std::make_unique<bool[]>(n);

    for (size_t i = 0; i < n; ++i) {
        if ((i & 65535) == 0) { poll_cancel(); }
        const bool admitted = valid[i] && std::isfinite(input_phase[i]) &&
            std::isfinite(input_coherence[i]) && input_coherence[i] >= cfg.minimum_coherence;
        if (admitted && (input_coherence[i] > 1.f ||
                         std::abs(input_phase[i]) > float(M_PI) + 1e-5f)) {
            throw std::invalid_argument("Admitted pixels need wrapped phase and coherence in [0,1]");
        }
        // Zero phase inside excluded pixels is only an extension for charge
        // bookkeeping. Coherence -1 prohibits all propagation through them,
        // including when the configured threshold is exactly zero.
        phase[i] = admitted ? input_phase[i] : 0.f;
        coherence[i] = admitted ? input_coherence[i] : -1.f;
        stats.input_valid_pixels += admitted;
    }
    if (stats.input_valid_pixels == 0) { return 5; }

    ICU icu;
    icu.numTrees(cfg.num_trees);
    icu.maxBranchLen(cfg.max_branch_length);
    icu.ratioDxDy(cfg.pixel_spacing_ratio);
    icu.initCorrThr(cfg.minimum_coherence);
    // Inspect every potential seed. Small regions are filtered after excluding
    // cuts, so a sparse upstream seed grid cannot silently miss an island.
    icu.numBsLines(1);
    icu.minBsPts(1);
    icu.minCCAreaFrac(0.5f / float(n));

    icu.getResidues(charge.get(), phase.data(), height, width);
    for (size_t y = 0; y + 1 < height; ++y) {
        for (size_t x = 0; x + 1 < width; ++x) {
            const size_t i = y * width + x;
            if (charge[i] == 0) { continue; }
            ++stats.algorithm_residue_count;
            if (coherence[i] >= 0.f && coherence[i + 1] >= 0.f &&
                coherence[i + width] >= 0.f && coherence[i + width + 1] >= 0.f) {
                ++stats.residue_count;
            }
        }
    }
    // ISCE3 ICU's default neutron modes are both off. The genuine residue/tree
    // solver and grass integration are retained; no synthetic quality tree is
    // substituted. Optional intensity/phase-gradient neutron APIs remain in
    // the vendored source but are not exposed by this bounded C ABI version.
    icu.growTrees(tree.get(), charge.get(), neutrons.get(), height, width, cfg.seed);
    poll_cancel();
    LabelMap labelmap;
    icu.growGrass<false>(raw_unwrapped.data(), raw_labels.data(), current.get(),
        nullptr, nullptr, labelmap, phase.data(), tree.get(), coherence.data(),
        cfg.minimum_coherence, height, width);
    poll_cancel();

    for (size_t i = 0; i < n; ++i) {
        cuts[i] = tree[i] ? 1 : 0;
        stats.branch_cut_pixels += cuts[i] != 0;
    }
    // A branch-cut pixel is not an admitted observation. Re-label connected
    // remnants after excluding cuts; independent components retain independent
    // integer-cycle gauges even if upstream temporarily used one raw label.
    std::vector<size_t> members;
    for (size_t seed = 0; seed < n; ++seed) {
        if ((seed & 65535) == 0) { poll_cancel(); }
        if (labels[seed] || tree[seed] || !raw_labels[seed] || coherence[seed] < 0.f) { continue; }
        const uint32_t raw_label = raw_labels[seed];
        const auto label = uint32_t(stats.component_count + 1);
        size_t anchor = seed;
        members.clear();
        members.push_back(seed);
        labels[seed] = label;
        for (size_t cursor = 0; cursor < members.size(); ++cursor) {
            if ((cursor & 4095) == 0) { poll_cancel(); }
            const size_t i = members[cursor];
            if (coherence[i] > coherence[anchor]) { anchor = i; }
            neighbours(i, height, width, [&](size_t j) {
                if (labels[j] == 0 && !tree[j] && raw_labels[j] == raw_label && coherence[j] >= 0.f) {
                    labels[j] = label;
                    members.push_back(j);
                }
            });
        }
        if (members.size() < cfg.minimum_component_pixels) {
            for (const size_t i : members) { labels[i] = UINT32_MAX; }
            continue;
        }
        const double gauge = std::round((double(raw_unwrapped[anchor]) - phase[anchor]) / TWO_PI);
        for (const size_t i : members) {
            const double cycles = std::round((double(raw_unwrapped[i]) - phase[i]) / TWO_PI) - gauge;
            out[i] = float(double(phase[i]) + cycles * TWO_PI);
        }
        ++stats.component_count;
        stats.output_valid_pixels += members.size();
    }
    for (size_t i = 0; i < n; ++i) {
        if (labels[i] == UINT32_MAX) { labels[i] = 0; }
    }
    if (stats.output_valid_pixels == 0) { return 5; }

    // A retained within-component edge must agree with its wrapped gradient.
    // Nonzero cycles indicate an uncut phase loop. Do not publish such a result.
    const auto check_edge = [&](size_t a, size_t b) {
        if (!labels[a] || labels[a] != labels[b]) { return; }
        const double dphi = double(phase[b]) - phase[a];
        const double principal = dphi - TWO_PI * std::floor((dphi + M_PI) / TWO_PI);
        const double cycles = std::round((double(out[b]) - out[a] - principal) / TWO_PI);
        stats.inconsistent_edges += cycles != 0.0;
    };
    for (size_t y = 0; y < height; ++y) {
        if ((y & 127) == 0) { poll_cancel(); }
        for (size_t x = 0; x < width; ++x) {
            const size_t i = y * width + x;
            if (x + 1 < width) { check_edge(i, i + 1); }
            if (y + 1 < height) { check_edge(i, i + width); }
        }
    }
    return stats.inconsistent_edges ? 4 : 0;
}
}

extern "C" {
S1_API const char *s1_icu_version(void) {
    return "ICU-ISCE3;commit=edc76bfdc03259b69c265997fe24d5f2250c516d;abi=1;serial;labels=u32";
}

S1_API int s1_icu_unwrap(int64_t height, int64_t width,
    const float *phase, const float *coherence, const uint8_t *valid,
    const s1_icu_config *config, float *unwrapped, uint32_t *components,
    uint8_t *branch_cuts, s1_icu_stats *stats,
    s1_icu_cancel_fn cancelled, void *userdata, char *error, uint64_t error_size) {
    set_error(error, error_size, "");
    if (!phase || !coherence || !valid || !config || !unwrapped || !components || !branch_cuts || !stats) {
        set_error(error, error_size, "Null ICU input/output/configuration buffer");
        return 1;
    }
    *stats = {};
    try {
        validate(height, width, *config);
        RuntimeContext context{cancelled, userdata, true};
        RuntimeScope scope(context);
        poll_cancel();
        const int result = run(size_t(height), size_t(width), phase, coherence, valid,
            *config, unwrapped, components, branch_cuts, *stats);
        poll_cancel();
        if (result == 4) { set_error(error, error_size, "ICU output contains unresolved within-component phase loops"); }
        else if (result == 5) { set_error(error, error_size, "No ICU component meets the supplied mask/coherence/size criteria"); }
        return result;
    } catch (const Cancelled &exc) {
        set_error(error, error_size, exc.what()); return 2;
    } catch (const std::bad_alloc &) {
        set_error(error, error_size, "ICU could not allocate its bounded working buffers"); return 3;
    } catch (const std::length_error &exc) {
        set_error(error, error_size, exc.what()); return 3;
    } catch (const std::invalid_argument &exc) {
        set_error(error, error_size, exc.what()); return 1;
    } catch (const std::exception &exc) {
        set_error(error, error_size, exc.what()); return 4;
    } catch (...) {
        set_error(error, error_size, "Unknown ICU C++ exception contained at the ABI boundary"); return 4;
    }
}
}
