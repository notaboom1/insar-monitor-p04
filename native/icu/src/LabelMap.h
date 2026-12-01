/* Adapted from ISCE3 ICU, commit edc76bfdc03259b69c265997fe24d5f2250c516d.
 * Copyright 2008-2019 California Institute of Technology. Apache-2.0.
 * Modifications: in-memory portability, RAII, cancellation, uint32 labels,
 * serial tree generation and efficient component bookkeeping. See ../UPSTREAM.md.
 */
#pragma once

#include <cstddef> // size_t
#include <cstdint> // uint32_t
#include <vector> // std::vector

namespace isce3::unwrap::icu
{

// \brief Table of connected component label equivalences
//
// Maintains a list of all connected component labels along with a mapping 
// to their minimum equivalent label.
class LabelMap
{
public:
    // Constructor
    LabelMap();
    // Add new label to table and return the label.
    uint32_t nextlabel();
    // Get mapped label.
    uint32_t getlabel(const uint32_t) const;
    // Update a label mapping.
    void setlabel(const uint32_t oldlabel, const uint32_t newlabel);
    // Get number of labels.
    size_t size() const;

private:
    // Table of label mappings.
    std::vector<uint32_t> _labels;
};

}

// Get inline implementations.
#define ISCE_UNWRAP_ICU_LABELMAP_ICC
#include "LabelMap.icc"
#undef ISCE_UNWRAP_ICU_LABELMAP_ICC
