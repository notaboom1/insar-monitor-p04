"""Portable C ABI replacement for the s1isp Cython adapter.

The decoding tables and native branches are the pinned Apache-2.0 s1isp
implementation, with bounds checks added at every bit access.
"""
import ctypes
import numpy as np

from ..._native import select_backend
from ...errors import ProcessingError


class HuffmanDecodingError(ValueError):
    pass


def decode(data, nsamples, brc, out=None, count=False):
    data = np.asarray(data)
    if data.ndim != 1 or data.dtype != np.uint8 or not data.flags.c_contiguous:
        raise ValueError('Huffman input must be a contiguous uint8 vector')
    if not 0 <= int(brc) <= 4 or isinstance(nsamples, bool) or not 0 <= nsamples <= 65536:
        raise ValueError('Invalid Huffman BRC or sample count')
    if data.size < 1 or data.size >= 2**31-1 or np.any(data > 1):
        raise ValueError('Invalid Huffman bit vector')
    if out is None:
        out = np.empty(nsamples, dtype=np.uint8)
    if (out.dtype != np.uint8 or out.ndim != 1 or out.size < nsamples
            or not out.flags.c_contiguous or not out.flags.writeable):
        raise ValueError('Invalid Huffman output buffer')
    library = select_backend('native')
    if not hasattr(library, 's1_huffman_decode'):
        raise ProcessingError('NATIVE_RAW_ABI_MISSING', 'Rebuild the native library with RAW support')
    pointer = ctypes.POINTER(ctypes.c_uint8)
    function = library.s1_huffman_decode
    function.argtypes = [ctypes.c_int, pointer, ctypes.c_int, ctypes.c_int, pointer]
    function.restype = ctypes.c_int
    used = function(data.size, data.ctypes.data_as(pointer), nsamples,
                    int(brc), out.ctypes.data_as(pointer))
    if used < 0:
        raise HuffmanDecodingError('Truncated or invalid Huffman codeword')
    return (out, used) if count else out
