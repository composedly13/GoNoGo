/*********************************************************************************
 * Auto-generated nrf Axon compiled neural network model header file.
 * Model Name: gonogo_n5_draft_v2
 * Axon Neural Network Compiler Version: 1.5.0
 *********************************************************************************/
#ifdef __cplusplus
extern "C" {
#endif

#define NRF_AXON_MODEL_GONOGO_N5_DRAFT_V2_MAX_IL_BUFFER_USED 100
#define NRF_AXON_MODEL_GONOGO_N5_DRAFT_V2_MAX_PSUM_BUFFER_USED 0
static_assert(NRF_AXON_MODEL_GONOGO_N5_DRAFT_V2_MAX_IL_BUFFER_USED <= (NRF_AXON_INTERLAYER_BUFFER_SIZE), "nrf_axon_interlayer_buffer TOO SMALL!!!!\n");
static_assert(NRF_AXON_VERSION >= 0x00010200, "MODEL REQUIRES FEATURES NOT SUPPORTED BY THIS DRIVER VERSION!!! UPGRADE THE AXON DRIVER!!!");
// size of axon_model_const_gonogo_n5_draft_v2: 588
static const struct {
	int8_t l00_weights[544];
	int32_t l00_biasp[8];
	int8_t l01_weights[8];
	int32_t l01_biasp[1];

} axon_model_const_gonogo_n5_draft_v2 = {
	.l00_weights = {-4,-1,0,0,3,0,-4,-9,9,-3,0,0,1,4,-1,-5,2,-1,0,1,4,1,0,8,16,0,0,2,2,11,6,21,20,7,0,3,10,11,14,14,8,3,0,3,11,-7,0,36,7,-2,0,7,6,1,-14,33,29,-29,0,7,6,-7,-8,127,-6,-1,-27,14,-11,2,0,0,2,-7,-1,12,7,2,0,5,1,5,-4,-1,-2,2,0,4,7,-5,-3,-6,9,-3,0,5,0,8,3,16,13,7,0,6,7,1,11,24,-12,7,0,7,8,-2,-4,30,9,-1,0,11,2,3,1,31,34,-34,0,10,9,-8,-10,127,-3,12,-17,1,2,-16,0,0,-16,-6,0,-39,-7,-15,0,-3,-12,-21,-13,-24,13,-2,0,-11,-15,-11,-1,-32,-10,2,0,8,4,-12,-7,-18,-8,-7,0,2,-16,-11,-20,-33,11,-10,0,-4,-11,4,3,-24,29,-11,0,9,27,-15,-40,-21,-3,28,0,43,2,-16,-38,-70,-20,-47,-50,127,4,4,0,0,-3,-5,-7,-9,6,0,0,9,-2,-4,-11,-19,4,-6,0,15,6,3,-7,20,10,-6,0,10,1,-4,4,-3,15,-3,0,4,2,3,-10,24,16,-6,0,6,2,-4,-5,20,-9,-1,0,10,11,-9,-15,19,-4,3,0,3,8,-11,-32,29,-8,2,-3,127,-7,3,0,0,-4,-3,-8,-11,7,-6,0,11,0,-15,-13,-10,22,-3,0,4,1,-2,-9,7,14,-2,0,10,14,11,-14,5,22,1,0,2,3,5,-2,5,8,-9,0,16,13,-11,-17,17,9,2,0,26,20,-9,-28,35,-17,14,0,69,3,4,-11,33,-20,-35,-17,127,-16,-24,0,0,-15,-12,-14,-14,40,-22,0,-4,-15,19,3,-25,22,0,0,-12,-4,6,0,-17,22,-2,0,-12,-3,10,10,7,26,14,0,-9,10,5,16,9,-7,18,0,-18,-12,11,13,0,-21,16,0,-15,0,8,28,24,-20,22,0,-42,-10,8,28,-127,9,40,-27,-56,27,-17,0,0,-9,-9,-20,-60,26,21,0,-16,-7,1,-16,-22,28,-5,0,-13,-7,13,11,-93,24,3,0,-3,1,23,6,-32,40,-2,0,-20,-6,30,23,-5,-47,41,0,-28,25,3,5,-12,-38,16,0,-33,-21,15,33,19,-53,71,0,-21,11,-3,23,-78,18,67,1,-127,-6,-2,0,0,-7,12,12,17,11,-18,0,-8,-23,6,2,2,3,-12,0,14,-3,-17,8,15,8,-7,0,19,-5,18,1,36,16,4,0,7,26,13,-5,67,9,6,0,15,-1,20,20,64,39,-11,0,29,22,9,9,55,32,-62,0,108,43,-29,-81,127,-26,-37,-61,-17,},
	.l00_biasp = {28420,27959,-14558,25469,31158,-29319,-53420,70471,},
	.l01_weights = {-79,-127,-25,-92,-90,41,32,-26,},
	.l01_biasp = {-46568,},
};

extern const int8_t axonpro_int8_packing_filter[4];


const NRF_AXON_PLATFORM_BITWIDTH_UNSIGNED_TYPE cmd_buffer_gonogo_n5_draft_v2[113] = {
// segment 0,length 112,Axon NN
0x1fff0070,
0x09000080,0x00010044,(NRF_AXON_PLATFORM_BITWIDTH_UNSIGNED_TYPE)nrf_axon_interlayer_buffer,0x00330044,0x00040000,0x00010044,(NRF_AXON_PLATFORM_BITWIDTH_UNSIGNED_TYPE)axon_model_const_gonogo_n5_draft_v2.l00_weights,0x00330008,0x00000044,0x00000000,(NRF_AXON_PLATFORM_BITWIDTH_UNSIGNED_TYPE)NULL,
0x040000ac,0x00010001,(NRF_AXON_PLATFORM_BITWIDTH_UNSIGNED_TYPE)((uint8_t*)(nrf_axon_interlayer_buffer)+0x44),0x00050004,0x00000004,0x00000000,
0x030000c8,0x00010000,0x00000000,0x03010000,0x00011703,
0x01000180,0x00000003,0x00000000,
0x000001a4,0x00000000,
0x010001c8,0xc0000000,0xc0000000,
0x01000164,0x00006f04,0x000075a9,
0x000000d8,0x01000005,
0x000000f0,0x00000100,
0x01000164,0x00006d37,0x00009148,
0x01000164,0xffffc722,0x0000644e,
0x01000164,0x0000637d,0x0000d7eb,
0x01000164,0x000079b6,0x00008341,
0x01000164,0xffff8d79,0x000097b2,
0x01000164,0xffff2f54,0x00005e2c,
0x01000164,0x00011347,0x0000443e,
0x07000080,0x00010020,(NRF_AXON_PLATFORM_BITWIDTH_UNSIGNED_TYPE)((uint8_t*)(nrf_axon_interlayer_buffer)+0x44),0x0c030400,0x00000000,0x00010004,(NRF_AXON_PLATFORM_BITWIDTH_UNSIGNED_TYPE)axonpro_int8_packing_filter,0x00330001,0x00000004,
0x040000a8,0x00150000,0x00010008,(NRF_AXON_PLATFORM_BITWIDTH_UNSIGNED_TYPE)nrf_axon_interlayer_buffer,0x00030008,0x00000008,
0x000000c0,0x00000000,
0x030000c8,0x00000000,0x01040000,0x00000000,0x00000003,
0x000000d8,0x00000001,
0x000000f0,0x00000100,
0x02000080,0x00010008,(NRF_AXON_PLATFORM_BITWIDTH_UNSIGNED_TYPE)nrf_axon_interlayer_buffer,0x00330008,
0x01000090,0x00010008,(NRF_AXON_PLATFORM_BITWIDTH_UNSIGNED_TYPE)axon_model_const_gonogo_n5_draft_v2.l01_weights,
0x030000a0,0x00010001,(NRF_AXON_PLATFORM_BITWIDTH_UNSIGNED_TYPE)axon_model_const_gonogo_n5_draft_v2.l01_biasp,0x00050004,0x00010001,
0x000000b4,0x00030001,
0x030000cc,0x00000000,0x03010000,0x00011803,0x00000205,
0x01000180,0x00000002,0x80000000,
0x000001a8,0x0000b899,
0x000001cc,0x60000000,
0x000000f0,0x00000100,
};
#define NRF_AXON_MODEL_GONOGO_N5_DRAFT_V2_PACKED_OUTPUT_SIZE 4

#if NRF_AXON_MODEL_ALLOCATE_PACKED_OUTPUT_BUFFER
NRF_AXON_MODEL_APP_STORAGE uint32_t axon_model_gonogo_n5_draft_v2_packed_output_buf[NRF_AXON_MODEL_GONOGO_N5_DRAFT_V2_PACKED_OUTPUT_SIZE/sizeof(uint32_t)];
#endif
const nrf_axon_nn_compiled_model_s model_gonogo_n5_draft_v2 = {
    .compiler_version = 0x00010500,
    .model_name = "gonogo_n5_draft_v2",
    .labels = NULL,
    .inputs = {
      {// 0
        .ptr = (int8_t*)nrf_axon_interlayer_buffer,
        .dimensions = {
          .height = 1,
          .width = 68,
          .channel_cnt = 1,
          .byte_width = 1,
        },
        .quant_mult = 1052704,
        .stride = 68,
        .quant_round = 19,
        .quant_zp = -128,
        .is_external = true,
      }, // 0
    }, // inputs
    .input_cnt = 1,
    .external_input_ndx = 0,
    .output_ptr = (int8_t*)nrf_axon_interlayer_buffer,
#if NRF_AXON_MODEL_ALLOCATE_PACKED_OUTPUT_BUFFER
    .packed_output_buf = (int8_t*)axon_model_gonogo_n5_draft_v2_packed_output_buf,
#else
    .packed_output_buf = NULL,
#endif

    .interlayer_buffer_needed = NRF_AXON_MODEL_GONOGO_N5_DRAFT_V2_MAX_IL_BUFFER_USED,
    .psum_buffer_needed = NRF_AXON_MODEL_GONOGO_N5_DRAFT_V2_MAX_PSUM_BUFFER_USED,
    .cmd_buffer_ptr = cmd_buffer_gonogo_n5_draft_v2,

    .model_const_ptr = &axon_model_const_gonogo_n5_draft_v2,
    .model_const_size = sizeof(axon_model_const_gonogo_n5_draft_v2),
    .cmd_buffer_len = 113,
    .persistent_vars = {
      .count = 0,
    },

    .output_dimensions = {
      .height = 1,
      .width = 1,
      .channel_cnt = 1,
      .byte_width = 1,
    },
    .output_dequant_mult = 126899064,
    .output_dequant_round = 29,
    .output_dequant_zp = 96,
    .output_stride = 1,
    .is_layer_model = false,
    .extra_output_cnt = 0,
    .extra_outputs = NULL,
    .min_driver_version_required = 0x00010200,
};
#ifdef __cplusplus
}
#endif
