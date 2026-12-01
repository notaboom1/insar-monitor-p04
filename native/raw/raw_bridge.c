#include "../isce2_s1_native.h"
#include "huffman.h"
#include <limits.h>

S1_API int s1_huffman_decode(int nbits, const uint8_t *bits,
                            int nsamples, int brc, uint8_t *out) {
    if (nbits < 1 || nbits >= INT_MAX || nsamples < 0 ||
        !bits || !out || brc < 0 || brc > 4) return -2;
    switch (brc) {
        case 0: return huffman_brc0(nbits, bits, nsamples, out);
        case 1: return huffman_brc1(nbits, bits, nsamples, out);
        case 2: return huffman_brc2(nbits, bits, nsamples, out);
        case 3: return huffman_brc3(nbits, bits, nsamples, out);
        case 4: return huffman_brc4(nbits, bits, nsamples, out);
    }
    return -2;
}
