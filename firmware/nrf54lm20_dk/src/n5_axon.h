#ifndef GNG_N5_AXON_H
#define GNG_N5_AXON_H

#include <stdint.h>

/* Source-model SHA-256 starts with 04 2F F4 61; INFO uses a little-endian u32. */
#define N5_AXON_MODEL_ID 0x61F42F04u

int n5_axon_init(void);
int n5_axon_predict(const uint8_t features[68], uint8_t *p_q);

#endif
