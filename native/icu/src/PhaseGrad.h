/* Adapted from ISCE3 ICU, commit edc76bfdc03259b69c265997fe24d5f2250c516d.
 * Copyright 2008-2019 California Institute of Technology. Apache-2.0.
 * Modifications: in-memory portability, RAII, cancellation, uint32 labels,
 * serial tree generation and efficient component bookkeeping. See ../UPSTREAM.md.
 */
#pragma once

#include <complex> // std::complex
#include <cstddef> // size_t

namespace isce3::unwrap::icu
{

// \brief Compute phase slope in x & y, smoothed by Gaussian kernel.
//
// The algorithm is the same as that developed by Madsen for estimation of the 
// doppler centroid.
//
// @param[out] phasegradx Phase gradient in x
// @param[out] phasegrady Phase gradient in y
// @param[in] intf Interferogram
// @param[in] length Tile length
// @param[in] width Tile width
// @param[in] winsize Kernel size
void calcPhaseGrad(
    float * phasegradx,
    float * phasegrady,
    const std::complex<float> * intf, 
    const size_t length,
    const size_t width,
    const int winsize);

}
