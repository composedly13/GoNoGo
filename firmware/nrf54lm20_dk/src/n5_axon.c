#include "n5_axon.h"

#include <assert.h>
#include <errno.h>
#include <math.h>
#include <stddef.h>

#include <axon/nrf_axon_platform.h>
#include <drivers/axon/nrf_axon_driver.h>
#include <drivers/axon/nrf_axon_nn_infer.h>

#include "generated/nrf_axon_model_gonogo_n5_draft_v2_.h"
#include "n5_quantize.h"

#define N5_INPUTS 68u

int n5_axon_init(void)
{
	nrf_axon_result_e result = nrf_axon_platform_init();

	if (result != NRF_AXON_RESULT_SUCCESS) {
		return -EIO;
	}

	result = nrf_axon_nn_model_validate(&model_gonogo_n5_draft_v2);
	if (result != NRF_AXON_RESULT_SUCCESS) {
		return -EINVAL;
	}

	if (nrf_axon_nn_model_init_vars(&model_gonogo_n5_draft_v2) != 0) {
		return -EIO;
	}

	return 0;
}

int n5_axon_predict(const uint8_t features[N5_INPUTS], uint8_t *p_q)
{
	const nrf_axon_nn_compiled_model_input_s *input_params =
		&model_gonogo_n5_draft_v2.inputs[model_gonogo_n5_draft_v2.external_input_ndx];
	int8_t input[N5_INPUTS];
	int8_t output[1];
	if (input_params->dimensions.width != N5_INPUTS ||
	    input_params->dimensions.height != 1 ||
	    input_params->dimensions.channel_cnt != 1 ||
	    input_params->quant_round > 31 ||
	    model_gonogo_n5_draft_v2.output_dimensions.width != 1 ||
	    model_gonogo_n5_draft_v2.output_dimensions.height != 1 ||
	    model_gonogo_n5_draft_v2.output_dimensions.channel_cnt != 1) {
		return -EINVAL;
	}

	for (size_t i = 0; i < N5_INPUTS; i++) {
		input[i] = n5_quantize_feature(features[i], input_params->quant_mult,
					       input_params->quant_round,
					       input_params->quant_zp);
	}

	nrf_axon_result_e result = nrf_axon_nn_model_infer_sync(
		&model_gonogo_n5_draft_v2, input, output);

	if (result != NRF_AXON_RESULT_SUCCESS) {
		return -EIO;
	}

	const float output_scale = (float)model_gonogo_n5_draft_v2.output_dequant_mult /
		(float)(1u << model_gonogo_n5_draft_v2.output_dequant_round);
	float logit = (float)(output[0] - model_gonogo_n5_draft_v2.output_dequant_zp) *
		output_scale;

	if (!isfinite(logit)) {
		return -ERANGE;
	}
	if (logit > 60.0f) {
		logit = 60.0f;
	} else if (logit < -60.0f) {
		logit = -60.0f;
	}
	const float probability = 1.0f / (1.0f + expf(-logit));
	*p_q = (uint8_t)floorf(probability * 255.0f + 0.5f);
	return 0;
}
