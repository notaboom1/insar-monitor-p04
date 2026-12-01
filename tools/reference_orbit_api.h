/* New developer-only interface declarations, Apache-2.0.
 *
 * This is not a copy of ISCE2's legacy-restricted orbit.h or geometry.h.
 * It supplies the C names needed to compile the unchanged Apache orbit.c in
 * an isolated reference library. The private structure layout is deliberately
 * local to that library; no ISCE2 framework binary ABI is claimed or used.
 * No interpolation or stencil arithmetic is implemented in this interface.
 */
#ifndef ISCE2_S1_REFERENCE_ORBIT_API_H
#define ISCE2_S1_REFERENCE_ORBIT_API_H

#include <math.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { WGS84_ORBIT = 1, SCH_ORBIT = 2 };
typedef struct {
    double *UTCtime;
    double *position;
    double *velocity;
    int nVectors;
    int basis;
    char yyyymmdd[256];
} cOrbit;

void initOrbit(cOrbit *, int, int);
int interpolateWGS84Orbit(cOrbit *, double, double *, double *);
int interpolateSCHOrbit(cOrbit *, double, double *, double *);

/* Original orbit.c also contains an unused text-file reader. MSVC has no
 * POSIX getline, so give that reader a portable implementation at compile
 * time. Reference comparisons never call any file-reader function.
 */
#ifdef _MSC_VER
static ptrdiff_t isce2_reference_getline(char **buffer, size_t *capacity, FILE *stream) {
    size_t count = 0;
    int ch;
    if (!buffer || !capacity || !stream) return -1;
    if (!*buffer) {
        *capacity = 128;
        *buffer = (char *)malloc(*capacity);
        if (!*buffer) return -1;
    }
    while ((ch = fgetc(stream)) != EOF) {
        if (count + 1 >= *capacity) {
            size_t next = *capacity < 128 ? 128 : *capacity * 2;
            char *grown;
            if (next <= *capacity) return -1;
            grown = (char *)realloc(*buffer, next);
            if (!grown) return -1;
            *buffer = grown;
            *capacity = next;
        }
        (*buffer)[count++] = (char)ch;
        if (ch == '\n') break;
    }
    if (count == 0 && ch == EOF) return -1;
    (*buffer)[count] = '\0';
    return (ptrdiff_t)count;
}
#define getline isce2_reference_getline
#endif
#endif
