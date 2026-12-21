#ifndef GNG_N5_QUANTIZE_H
#define GNG_N5_QUANTIZE_H

#include <stdint.h>

/* Quantize a non-negative feature using the TFLite input scale metadata.
 * quant_round must be in [0, 31]; feature_q is in [0, 127].
 */
static inline int8_t n5_quantize_feature(uint8_t feature_q, uint32_t quant_mult,
					 uint8_t quant_round, int32_t zero_point)
{
	int64_t scaled = (int64_t)feature_q * quant_mult;

	if (quant_round > 0) {
		scaled += (int64_t)1 << (quant_round - 1);
	}
	scaled >>= quant_round;
	scaled += zero_point;

	if (scaled > INT8_MAX) {
		scaled = INT8_MAX;
	} else if (scaled < INT8_MIN) {
		scaled = INT8_MIN;
	}

	return (int8_t)scaled;
}

#endif
