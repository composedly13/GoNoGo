#include "n5_mlp8.h"
#include "n5_model_weights.h"

#include <math.h>
#include <stddef.h>

int n5_mlp8_predict(const uint8_t features[N5_MLP8_FEATURES], uint8_t *p_q)
{
    if (features == NULL || p_q == NULL) {
        return -1;
    }

    float normalized[N5_MLP8_FEATURES];
    float hidden[8];
    for (unsigned i = 0; i < N5_MLP8_FEATURES; ++i) {
        if (features[i] > 127u) {
            return -1;
        }
        float dequantized = (float)features[i] / 127.0f;
        normalized[i] = (dequantized - n5_mean[i]) / n5_std[i];
    }

    for (unsigned j = 0; j < 8u; ++j) {
        float sum = n5_b1[j];
        for (unsigned i = 0; i < N5_MLP8_FEATURES; ++i) {
            sum += normalized[i] * n5_w1[i][j];
        }
        hidden[j] = sum > 0.0f ? sum : 0.0f;
    }

    float logit = n5_b2[0];
    for (unsigned j = 0; j < 8u; ++j) {
        logit += hidden[j] * n5_w2[j];
    }
    if (logit > 60.0f) {
        logit = 60.0f;
    } else if (logit < -60.0f) {
        logit = -60.0f;
    }
    float probability = 1.0f / (1.0f + expf(-logit));
    float quantized = floorf(probability * 255.0f + 0.5f);
    if (quantized < 0.0f) {
        quantized = 0.0f;
    } else if (quantized > 255.0f) {
        quantized = 255.0f;
    }
    *p_q = (uint8_t)quantized;
    return 0;
}
