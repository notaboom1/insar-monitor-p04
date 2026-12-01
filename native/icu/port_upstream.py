#!/usr/bin/env python3
"""Reproduce the documented embedded ICU source changes. Developer-only tool.

Inputs are the exact pinned ISCE3 files retained in upstream/. This script does
not fetch code, compile binaries, or execute while processing user data.
"""
from pathlib import Path
import hashlib
import json

ROOT = Path(__file__).resolve().parent
HEADER = '''/* Adapted from ISCE3 ICU, commit edc76bfdc03259b69c265997fe24d5f2250c516d.
 * Copyright 2008-2019 California Institute of Technology. Apache-2.0.
 * Modifications: in-memory portability, RAII, cancellation, uint32 labels,
 * serial tree generation and efficient component bookkeeping. See ../UPSTREAM.md.
 */
'''

def replace(text, before, after, count=None):
    found = text.count(before)
    if not found or (count is not None and found != count):
        raise RuntimeError(f"Pinned source no longer matches ({found}): {before[:80]!r}")
    return text.replace(before, after)

def convert(name, text):
    # A widened label does not change the integer-cycle algorithm.
    text = text.replace('uint8_t', 'uint32_t').replace('UINT8_MAX', 'UINT32_MAX')
    text = text.replace('#include <exception>', '#include <stdexcept>')
    if name == 'ICU.h':
        text = replace(text, '#include <isce3/io/Raster.h> // isce3::io::Raster',
                       '#include "Runtime.h"\nnamespace isce3::io { class Raster; }', 1)
    if name == 'SearchTable.h':
        text = replace(text, 'offset2_t * _searchpts;', 'std::unique_ptr<offset2_t[]> _searchpts;', 1)
        text = replace(text, 'size_t * _npts;', 'std::unique_ptr<size_t[]> _npts;', 1)
    if name == 'SearchTable.icc':
        text = replace(text, '_searchpts = new offset2_t[w*w];', '_searchpts.reset(new offset2_t[w*w]);', 1)
        text = replace(text, '_npts = new size_t[maxdist+1];', '_npts.reset(new size_t[maxdist+1]);', 1)
        text = replace(text, 'auto distSq = new float[w*w];', 'auto distSq = std::make_unique<float[]>(w*w);', 1)
        text = replace(text, 'auto visited = new bool[w*w];', 'auto visited = std::make_unique<bool[]>(w*w);', 1)
        text = text.replace('    delete[] distSq;\n', '').replace('    delete[] visited;\n', '')
        text = text.replace('    delete[] _searchpts;\n', '').replace('    delete[] _npts;\n', '')
        text = replace(text, 'for (int d = 1; d <= maxdist; ++d)\n    {',
                       'for (int d = 1; d <= maxdist; ++d)\n    {\n        poll_cancel();', 1)
    if name == 'Tree.cpp':
        text = replace(text, 'bool * _contains;', 'std::unique_ptr<bool[]> _contains;', 1)
        text = replace(text, '_contains = new bool[tilesize];', '_contains.reset(new bool[tilesize]);', 1)
        text = text.replace('    delete[] _contains;\n', '')
        for var, typ, size in [('resid','idx2_t','tilesize'),('visited','bool','tilesize'),('residshfl','idx2_t','nresid')]:
            text = replace(text, f'auto {var} = new {typ}[{size}];',
                           f'auto {var}_owner = std::make_unique<{typ}[]>({size});\n        auto {var} = {var}_owner.get();', 1)
            text = text.replace(f'        delete[] {var};\n', '').replace(f'    delete[] {var};\n', '')
        text = text.replace('    #pragma omp parallel for shared(searchtable)\n',
                            '    // Serial execution avoids shared-bool write races and bounds memory.\n')
        text = replace(text, 'for (int r = 0; r < nresid; ++r)\n        {',
                       'for (size_t r = 0; r < nresid; ++r)\n        {\n            if ((r & 63) == 0) { poll_cancel(); }', 1)
        text = replace(text, 'for (int l = 1; l <= maxbranchlen; ++l)\n    {',
                       'for (int l = 1; l <= maxbranchlen; ++l)\n    {\n        poll_cancel();', 1)
        text = replace(text, 'for (size_t s = 0; s < nsearchpts; ++s)\n            {',
                       'for (size_t s = 0; s < nsearchpts; ++s)\n            {\n                if ((s & 4095) == 0) { poll_cancel(); }', 1)
        # The original bounded search may leave an unbalanced twig. A branch to
        # ground closes it explicitly; this adds cuts, never invents phase.
        marker = '\n}\n\nvoid ICU::growTrees('
        completion = '''
    if (twigcharge != 0 && runtime_context && runtime_context->finish_open_trees)
    {
        idx2_t endpoint = root;
        size_t best = std::min({root[0], width - 1 - root[0], root[1], length - 1 - root[1]});
        for (size_t t = 0; t < twig.size(); ++t)
        {
            const auto point = twig[t];
            const auto distance = std::min({point[0], width - 1 - point[0], point[1], length - 1 - point[1]});
            if (distance < best) { best = distance; endpoint = point; }
        }
        if (endpoint[0] == best) { branchcutHoriz(tree, 0, endpoint[0], endpoint[1], width); }
        else if (width - 1 - endpoint[0] == best) { branchcutHoriz(tree, endpoint[0], width - 1, endpoint[1], width); }
        else if (endpoint[1] == best) { branchcutVert(tree, endpoint[0], 0, endpoint[1], width); }
        else { branchcutVert(tree, endpoint[0], endpoint[1], length - 1, width); }
    }
}

void ICU::growTrees('''
        text = replace(text, marker, '\n' + completion, 1)
    if name == 'Grass.cpp':
        text = replace(text, 'size_t * ccsize, \n', 'size_t * ccsize,\n    std::vector<size_t> & members,\n', 1)
        text = replace(text, '''    // Init mask of pixels in the current connected component.
    const size_t tilesize = length * width;
    for (size_t i = 0; i < tilesize; ++i) { currcc[i] = false; }
''', '''    // The caller clears only the previous component's members.
''', 1)
        text = replace(text, 'auto newlist = new idx2_t[tilesize];\n    auto oldlist = new idx2_t[tilesize];',
                       'std::vector<idx2_t> newlist;\n    std::vector<idx2_t> oldlist;', 1)
        text = replace(text, 'oldlist[0] = seed;', 'oldlist.push_back(seed);\n    members.push_back(iseed);', 1)
        text = replace(text, '        nnew = 0;', '        nnew = 0;\n        newlist.clear();\n        poll_cancel();', 1)
        text = replace(text, 'currcc[inewpix] = true;', 'currcc[inewpix] = true;\n                members.push_back(inewpix);', 1)
        text = replace(text, 'newlist[nnew] = newpix;', 'newlist.push_back(newpix);', 1)
        text = text.replace('    delete[] newlist;\n', '').replace('    delete[] oldlist;\n', '')
        text = replace(text, '        ccl[i] = 0;\n', '        ccl[i] = 0;\n        currcc[i] = false;\n', 1)
        text = replace(text, '    // Loop over 2D grid of seeds',
                       '    std::vector<size_t> members;\n\n    // Loop over 2D grid of seeds', 1)
        text = replace(text, 'for (size_t sj = seedRowSpcng/2; sj < length; sj += seedRowSpcng)\n    {',
                       'for (size_t sj = seedRowSpcng/2; sj < length; sj += seedRowSpcng)\n    {\n        poll_cancel();', 1)
        text = replace(text, '            size_t ccsize;\n',
                       '            for (const auto i : members) { currcc[i] = false; }\n            members.clear();\n            size_t ccsize;\n', 1)
        text = replace(text, 'unw, currcc, &ccsize, phase,', 'unw, currcc, &ccsize, members, phase,', 1)
        text = text.replace('for (size_t i = 0; i < tilesize; ++i)\n                        {\n                            if (currcc[i])',
                            'for (const auto i : members)\n                        {\n                            if (currcc[i])')
        text = text.replace('for (size_t i = 0; i < tilesize; ++i)\n                {\n                    if (currcc[i])',
                            'for (const auto i : members)\n                {\n                    if (currcc[i])')
    if name == 'Neutron.cpp':
        for var,typ in [('phasegradx','float'),('phasegrady','float'),('intensity','float')]:
            text = replace(text, f'auto {var} = new {typ}[tilesize];',
                           f'auto {var}_owner = std::make_unique<{typ}[]>(tilesize);\n        auto {var} = {var}_owner.get();', 1)
            text = text.replace(f'        delete[] {var};\n', '')
    if name == 'PhaseGrad.cpp':
        text = '#include "Runtime.h"\n' + text
        text = text.replace('    #pragma omp parallel for collapse(2)\n', '')
        text = replace(text, 'auto weights = new float[winsize * winsize];',
                       'auto weights = std::make_unique<float[]>(winsize * winsize);', 1)
        text = text.replace('    delete[] weights;\n', '')
    if name == 'Residue.cpp':
        text = replace(text, 'for (size_t j = 0; j < length-1; ++j)\n    {',
                       'for (size_t j = 0; j < length-1; ++j)\n    {\n        if ((j & 255) == 0) { poll_cancel(); }', 1)
    return HEADER + text

def main():
    manifest = json.loads((ROOT/'upstream'/'manifest.json').read_text())
    for item in manifest['files']:
        name = Path(item['path']).name
        source = ROOT/'upstream'/name
        raw = source.read_bytes()
        if hashlib.sha256(raw).hexdigest() != item['sha256']:
            raise RuntimeError(f'Pinned source hash mismatch: {name}')
        if name in {'LICENSE','Unwrap.cpp'}:
            continue
        (ROOT/'src'/name).write_text(convert(name, raw.decode()), encoding='utf-8')

if __name__ == '__main__':
    main()
