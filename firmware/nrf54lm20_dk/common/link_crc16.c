#include "link_crc16.h"

uint16_t link_crc16_update(uint16_t crc, const uint8_t *data, size_t length)
{
    for (size_t i = 0; i < length; i++) {
        crc ^= (uint16_t)((uint16_t)data[i] << 8);
        for (unsigned bit = 0; bit < 8; bit++) {
            const uint16_t polynomial = (crc & UINT16_C(0x8000))
                ? UINT16_C(0x1021) : 0;
            crc = (uint16_t)((uint16_t)(crc << 1) ^ polynomial);
        }
    }
    return crc;
}
