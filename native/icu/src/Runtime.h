/* Embedded ICU port support. Original ICU algorithm: ISCE3, Apache-2.0.
 * Copyright 2008-2019 California Institute of Technology.
 * See ../UPSTREAM.md and ../../../third_party/ISCE3_LICENSE.txt.
 * New runtime containment and cancellation support added by this project.
 */
#pragma once
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <memory>
#include <stdexcept>
#include <vector>

#ifndef M_PI
#define M_PI 3.141592653589793238462643383279502884
#endif

namespace isce3::unwrap::icu {
using CancelCallback = int (*)(void *);
struct Cancelled final : std::exception {
    const char *what() const noexcept override { return "ICU operation cancelled"; }
};
struct RuntimeContext {
    CancelCallback cancelled = nullptr;
    void *userdata = nullptr;
    // Complete unbalanced twigs at the image boundary after the bounded search.
    // Disabled when running raw upstream-equivalence kernel checks.
    bool finish_open_trees = true;
};
inline thread_local RuntimeContext *runtime_context = nullptr;
class RuntimeScope final {
    RuntimeContext *previous;
public:
    explicit RuntimeScope(RuntimeContext &current) : previous(runtime_context) {
        runtime_context = &current;
    }
    ~RuntimeScope() { runtime_context = previous; }
    RuntimeScope(const RuntimeScope &) = delete;
    RuntimeScope &operator=(const RuntimeScope &) = delete;
};
inline void poll_cancel() {
    if (runtime_context && runtime_context->cancelled &&
        runtime_context->cancelled(runtime_context->userdata)) {
        throw Cancelled();
    }
}
}
