#ifndef GNG_N5_MLP8_H
#define GNG_N5_MLP8_H

#include <stdint.h>

#define N5_MLP8_FEATURES 68u

/* Experimental CPU inference for the local N5 synthetic-data model. */
int n5_mlp8_predict(const uint8_t features[N5_MLP8_FEATURES], uint8_t *p_q);

#endif
