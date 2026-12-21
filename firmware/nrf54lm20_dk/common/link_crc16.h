#ifndef GNG_LINK_CRC16_H
#define GNG_LINK_CRC16_H

#include <stddef.h>
#include <stdint.h>

#define LINK_CRC16_INITIAL UINT16_C(0xFFFF)

/* CRC-16/CCITT-FALSE: polynomial 0x1021, no reflection, xorout 0.
 * Start with LINK_CRC16_INITIAL; pass the previous result for another chunk.
 * data must address length readable bytes; NULL is allowed only for length 0.
 * This utility does not choose frame coverage or CRC byte order on the wire.
 */
uint16_t link_crc16_update(uint16_t crc, const uint8_t *data, size_t length);

#endif
