// Portable C ABI around ISCE2's unmodified Hermite implementation, plus a new
// Lanczos sinc resampler. See UPSTREAM.md for provenance and differences.
#include "isce2_s1_native.h"
#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>

extern "C" void orbitHermite(double x[][3], double v[][3], double *t,
                             double time, double *xx, double *vv);

namespace {
constexpr double pi = 3.141592653589793238462643383279502884;
double sinc(double x) {
    if (std::abs(x) < 1.0e-13) return 1.0;
    return std::sin(pi * x) / (pi * x);
}
double lanczos(double x, int width) {
    if (std::abs(x) >= width) return 0.0;
    return sinc(x) * sinc(x / width);
}
bool good_length(int64_t n, size_t item_size) {
    return n >= 0 && static_cast<uint64_t>(n) <=
        std::numeric_limits<size_t>::max() / item_size;
}
}

const char *s1_native_version(void) { return "isce2-s1-native/0.3.0;abi=1"; }

int s1_orbit_interpolate(int64_t n, const double *times,
    const double *positions, const double *velocities, int64_t m,
    const double *queries, double *out_positions, double *out_velocities) {
    if (n < 4 || !good_length(n, 3 * sizeof(double)) ||
        !good_length(m, 3 * sizeof(double)) || !times || !positions ||
        !velocities || (m && (!queries || !out_positions || !out_velocities))) return 1;
    for (int64_t i = 0; i < n; ++i) {
        if (!std::isfinite(times[i]) || (i && times[i] <= times[i-1])) return 2;
        for (int k=0; k<3; ++k)
            if (!std::isfinite(positions[3*i+k]) || !std::isfinite(velocities[3*i+k])) return 2;
    }
    for (int64_t q=0; q<m; ++q)
        if (!std::isfinite(queries[q]) || queries[q] < times[0] || queries[q] > times[n-1]) return 3;
    for (int64_t q=0; q<m; ++q) {
        // Same four-vector selection as ISCE2 interpolateWGS84Orbit, orbit.c.
        int64_t start = std::lower_bound(times, times+n, queries[q]) - times - 2;
        start = std::max<int64_t>(0, std::min<int64_t>(start, n-4));
        double x[4][3], v[4][3], t[4];
        const double origin = times[start];
        for (int j=0; j<4; ++j) {
            t[j] = times[start+j] - origin;
            for (int k=0; k<3; ++k) {
                x[j][k] = positions[3*(start+j)+k];
                v[j][k] = velocities[3*(start+j)+k];
            }
        }
        orbitHermite(x, v, t, queries[q]-origin, out_positions+3*q, out_velocities+3*q);
    }
    return 0;
}

int s1_resample_complex(int64_t height, int64_t width, const float *source,
    const uint8_t *valid, int64_t count, const double *rows, const double *cols,
    const double *doppler, int32_t half_width, float *output, uint8_t *output_valid) {
    if (height <= 0 || width <= 0 || !source || !valid || half_width < 2 ||
        half_width > 32 || !good_length(count, 2*sizeof(float)) ||
        width > std::numeric_limits<int64_t>::max()/height ||
        !good_length(height*width, 2*sizeof(float)) ||
        (count && (!rows || !cols || !output || !output_valid))) return 1;
    const float nan = std::numeric_limits<float>::quiet_NaN();
    for (int64_t q=0; q<count; ++q) {
        output[2*q] = output[2*q+1] = nan;
        output_valid[q] = 0;
        const double row=rows[q], col=cols[q], dc=doppler ? doppler[q] : 0.0;
        if (!std::isfinite(row) || !std::isfinite(col) || !std::isfinite(dc) ||
            row<0 || col<0 || row>height-1 || col>width-1) continue;
        const int64_t iy=static_cast<int64_t>(std::floor(row));
        const int64_t ix=static_cast<int64_t>(std::floor(col));
        double wx[64];
        for (int k=0; k<2*half_width; ++k)
            wx[k]=lanczos(col-(ix+1-half_width+k),half_width);
        double re=0, im=0, norm=0;
        bool good=true;
        for (int jy=1-half_width; jy<=half_width && good; ++jy) {
            const int64_t sy=iy+jy;
            const double wy=lanczos(row-sy,half_width);
            if (std::abs(wy)<1e-14) continue;
            if (sy<0 || sy>=height) { good=false; break; }
            const double phase=dc*(row-sy), cr=std::cos(phase), ci=std::sin(phase);
            for (int jx=1-half_width; jx<=half_width; ++jx) {
                const int64_t sx=ix+jx;
                const double w=wy*wx[jx+half_width-1];
                if (std::abs(w)<1e-14) continue;
                if (sx<0 || sx>=width) { good=false; break; }
                const int64_t index=sy*width+sx;
                if (!valid[index] || !std::isfinite(source[2*index]) ||
                    !std::isfinite(source[2*index+1])) {good=false; break;}
                const double a=source[2*index], b=source[2*index+1];
                re += w*(a*cr-b*ci); im += w*(a*ci+b*cr); norm += w;
            }
        }
        if (good && std::abs(norm)>1e-12 && std::isfinite(re) && std::isfinite(im)) {
            output[2*q]=static_cast<float>(re/norm);
            output[2*q+1]=static_cast<float>(im/norm);
            output_valid[q]=1;
        }
    }
    return 0;
}
