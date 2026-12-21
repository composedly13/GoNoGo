#include "trace_format.h"

#include <inttypes.h>
#include <stdio.h>
#include <time.h>

static const char *const k_source_class[] = {
    [TRACE_SOURCE_CASE] = "CASE",
    [TRACE_SOURCE_GROUP] = "GROUP",
    [TRACE_SOURCE_LOCAL] = "LOCAL",
};

static const char *const k_command_kind[] = {
    [TRACE_COMMAND_ON] = "ON",
    [TRACE_COMMAND_OFF] = "OFF",
    [TRACE_COMMAND_TOGGLE] = "TOGGLE",
};

static void quoted_or_null(char *out, size_t size, const char *value)
{
    if (value) {
        snprintf(out, size, "\"%s\"", value);
    } else {
        snprintf(out, size, "null");
    }
}

/* RFC 3339 UTC with milliseconds */
static void format_timestamp(char *out, size_t size, int64_t unix_ms)
{
    time_t seconds = (time_t)(unix_ms / 1000);
    struct tm utc;
    gmtime_r(&seconds, &utc);
    snprintf(out, size, "%04d-%02d-%02dT%02d:%02d:%02d.%03dZ", utc.tm_year + 1900, utc.tm_mon + 1, utc.tm_mday,
             utc.tm_hour, utc.tm_min, utc.tm_sec, (int)(unix_ms % 1000));
}

void trace_format(char *out, size_t size, const char *device_id, const char *boot_id, const trace_entry_t *entry)
{
    const trace_record_t *r = &entry->record;
    char timestamp[96]; /* sized for the widest ints the compiler assumes, the text is 24 characters */
    char cfid[20] = "";
    char token[64] = "local:button0";
    char fabric_context[24] = "null";
    char fabric_index[8] = "null";
    char peer_node_id[24] = "null";
    char group_id[12] = "null";
    char matter_command[40];
    char result[48] = "SUCCESS";

    format_timestamp(timestamp, sizeof(timestamp), entry->unix_ms);
    if (r->source != TRACE_SOURCE_LOCAL) {
        snprintf(cfid, sizeof(cfid), "%016" PRIX64, r->compressed_fabric_id);
        snprintf(fabric_context, sizeof(fabric_context), "\"%s\"", cfid);
        snprintf(fabric_index, sizeof(fabric_index), "%u", (unsigned)r->fabric_index);
    }
    if (r->source == TRACE_SOURCE_CASE) {
        snprintf(token, sizeof(token), "case:%s:%016" PRIX64, cfid, r->subject);
        snprintf(peer_node_id, sizeof(peer_node_id), "\"%016" PRIX64 "\"", r->subject);
    } else if (r->source == TRACE_SOURCE_GROUP) {
        snprintf(token, sizeof(token), "group:%s:%04X", cfid, (unsigned)(r->subject & 0xFFFF));
        snprintf(group_id, sizeof(group_id), "\"%04X\"", (unsigned)(r->subject & 0xFFFF));
    }
    quoted_or_null(matter_command, sizeof(matter_command), r->matter_command);
    if (r->failure) {
        snprintf(result, sizeof(result), "FAILURE:%s", r->failure);
    }

    snprintf(out, size,
             "{\"schema_version\":\"trace/1\",\"device_id\":\"%s\",\"boot_id\":\"%s\",\"seq\":%" PRIu32
             ",\"mono_ms\":%" PRIu32 ",\"timestamp\":\"%s\",\"time_synced\":%s"
             ",\"source_class\":\"%s\",\"source_token\":\"%s\",\"fabric_context\":%s,\"fabric_index\":%s"
             ",\"case_peer_node_id\":%s,\"group_id\":%s,\"auth_mode\":\"%s\",\"command_kind\":\"%s\""
             ",\"matter_command\":%s,\"local_input\":%s,\"resolved_target\":\"ep1/OnOff\""
             ",\"pre_state\":%s,\"post_state\":%s,\"result\":\"%s\",\"delta_t\":%.3f}",
             device_id, boot_id, entry->seq, r->mono_ms, timestamp, entry->time_synced ? "true" : "false",
             k_source_class[r->source], token, fabric_context, fabric_index, peer_node_id, group_id,
             k_source_class[r->source], k_command_kind[r->command_kind], matter_command,
             r->source == TRACE_SOURCE_LOCAL ? "\"button_press\"" : "null", r->pre_state ? "true" : "false",
             r->post_state ? "true" : "false", result, entry->delta_t);
}
