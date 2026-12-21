#ifndef GNG_LINK_CORE_H
#define GNG_LINK_CORE_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#define LINK_MAX_FRAME 244u
#define LINK_ASSEMBLY_MS 50u
#define LINK_FW_BUILD 0x00000402u
#define LINK_EXPERIMENTAL_MODEL_SPEC 0xFDu
#define LINK_EXPERIMENTAL_MODEL_ENGINE 4u /* local Axon NPU test; not contract engine 2 */
#define LINK_MODEL_NEUTON 0x01u
#define LINK_MODEL_AXON 0x02u
typedef void (*link_emit)(const uint8_t *frame, size_t length, void *context);
typedef bool (*link_model_callback)(uint8_t selection, const uint8_t features[68],
                                    uint8_t *engine, uint8_t *p_q,
                                    uint32_t *infer_us, void *context);
struct link_app {
    uint8_t buffer[LINK_MAX_FRAME];
    uint64_t arrival_ms[LINK_MAX_FRAME];
    size_t used;
    uint16_t error_count;
    uint32_t infer_count;
    uint8_t models;
    uint32_t neuton_model_id;
    uint32_t axon_model_id;
    link_model_callback model_callback;
    void *model_context;
};
void link_init(struct link_app *app);
void link_set_model_info(struct link_app *app, uint8_t models,
                         uint32_t neuton_model_id, uint32_t axon_model_id);
void link_set_model_callback(struct link_app *app, link_model_callback callback, void *context);
void link_feed(struct link_app *app, uint8_t byte, uint64_t now_ms, link_emit emit, void *context);
void link_tick(struct link_app *app, uint64_t now_ms, link_emit emit, void *context);
void link_rx_lost(struct link_app *app);
uint8_t link_confidence(uint8_t p);
#endif
