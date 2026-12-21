/*
 * Source Attribution for Matter commands on the bulb node.
 *
 * connectedhomeip calls chip::DataModelCallbacks right before and right after it dispatches
 * each command (src/app/CommandHandlerImpl.cpp), with the authenticated subject of the session.
 * For OnOff commands on the light endpoint the hook takes the fabric index, the subject
 * (CASE peer node id or group id) and the auth mode before the dispatch, and the resulting
 * OnOff state after it, then queues one record. It never rejects or delays a command.
 *
 * Nothing is derived or guessed: when the fabric of a command cannot be resolved the record
 * is dropped and counted instead of being given a made-up source.
 */

#include <inttypes.h>

#include <esp_log.h>
#include <esp_timer.h>

#include <esp_matter.h>

#include <access/SubjectDescriptor.h>
#include <app/ConcreteCommandPath.h>
#include <app/server/Server.h>
#include <app/util/MatterCallbacks.h>
#include <credentials/FabricTable.h>
#include <lib/core/NodeId.h>

#include <app_priv.h>
#include <app_stats.h>
#include <worker.h>

using namespace chip::app::Clusters;
using namespace esp_matter;

static const char *TAG = "source_hook";

extern uint16_t light_endpoint_id;

static uint32_t s_pase_commands;      /* for status.pase_commands */
static uint32_t s_unresolved_sources; /* commands dropped because their fabric was not found */

uint32_t app_pase_commands(void)
{
    return s_pase_commands;
}

uint32_t app_source_unresolved(void)
{
    return s_unresolved_sources;
}

uint8_t app_fabric_count(void)
{
    lock::ScopedChipStackLock lock(portMAX_DELAY);
    return chip::Server::GetInstance().GetFabricTable().FabricCount();
}

void app_fabric_ids_json(char *out, size_t size)
{
    lock::ScopedChipStackLock lock(portMAX_DELAY);

    /* One entry is "XXXXXXXXXXXXXXXX" plus a comma: 19 characters, and the closing bracket must still fit. */
    size_t used = snprintf(out, size, "[");
    bool first = true;
    for (const chip::FabricInfo &fabric : chip::Server::GetInstance().GetFabricTable()) {
        if (used + 19 + 2 > size) {
            break;
        }
        used += snprintf(out + used, size - used, "%s\"%016" PRIX64 "\"", first ? "" : ",",
                         (uint64_t)fabric.GetCompressedFabricId());
        first = false;
    }
    snprintf(out + used, size - used, "]");
}

static bool light_is_on()
{
    esp_matter_attr_val_t val = esp_matter_invalid(NULL);
    attribute::get_val(attribute::get(light_endpoint_id, OnOff::Id, OnOff::Attributes::OnOff::Id), &val);
    return val.val.b;
}

/* On-type commands are ON, Off-type commands are OFF, Toggle is TOGGLE (common contract A.7.1). */
static bool describe_command(chip::CommandId command_id, trace_record_t &record)
{
    switch (command_id) {
    case OnOff::Commands::Off::Id:
        record.command_kind = TRACE_COMMAND_OFF;
        record.matter_command = "Off";
        return true;
    case OnOff::Commands::On::Id:
        record.command_kind = TRACE_COMMAND_ON;
        record.matter_command = "On";
        return true;
    case OnOff::Commands::Toggle::Id:
        record.command_kind = TRACE_COMMAND_TOGGLE;
        record.matter_command = "Toggle";
        return true;
    case OnOff::Commands::OffWithEffect::Id:
        record.command_kind = TRACE_COMMAND_OFF;
        record.matter_command = "OffWithEffect";
        return true;
    case OnOff::Commands::OnWithRecallGlobalScene::Id:
        record.command_kind = TRACE_COMMAND_ON;
        record.matter_command = "OnWithRecallGlobalScene";
        return true;
    case OnOff::Commands::OnWithTimedOff::Id:
        record.command_kind = TRACE_COMMAND_ON;
        record.matter_command = "OnWithTimedOff";
        return true;
    default:
        return false;
    }
}

class SourceHook : public chip::DataModelCallbacks {
public:
    void Install()
    {
        /* Chain to whatever was installed before. It may be nothing, and a second Install() must not chain to itself. */
        chip::DataModelCallbacks *previous = chip::DataModelCallbacks::SetInstance(this);
        if (previous != this) {
            mNext = previous;
        }
    }

    void AttributeOperation(OperationType operation, OperationOrder order,
                            const chip::app::ConcreteAttributePath &path) override
    {
        if (mNext) {
            mNext->AttributeOperation(operation, order, path);
        }
    }

    CHIP_ERROR PreCommandReceived(const chip::app::ConcreteCommandPath &path,
                                  const chip::Access::SubjectDescriptor &subject) override
    {
        /* A previously installed instance keeps its say. This hook itself never returns an error,
         * so a missing previous instance cannot turn into a rejected command. */
        CHIP_ERROR err = mNext ? mNext->PreCommandReceived(path, subject) : CHIP_NO_ERROR;
        mPending = false;
        if (err == CHIP_NO_ERROR) {
            Capture(path, subject);
        }
        return err;
    }

    void PostCommandReceived(const chip::app::ConcreteCommandPath &path,
                             const chip::Access::SubjectDescriptor &subject) override
    {
        if (mPending) {
            /* Same call stack as the dispatch: the command has been handled, the state is final. */
            mPending = false;
            mRecord.post_state = light_is_on();
            worker_enqueue(&mRecord);
        }
        if (mNext) {
            mNext->PostCommandReceived(path, subject);
        }
    }

private:
    void Capture(const chip::app::ConcreteCommandPath &path, const chip::Access::SubjectDescriptor &subject)
    {
        if (path.mEndpointId != light_endpoint_id || path.mClusterId != OnOff::Id) {
            return;
        }

        trace_record_t record = {};
        if (!describe_command(path.mCommandId, record)) {
            return;
        }

        switch (subject.authMode) {
        case chip::Access::AuthMode::kCase:
            record.source = TRACE_SOURCE_CASE;
            record.subject = subject.subject;
            break;
        case chip::Access::AuthMode::kGroup:
            record.source = TRACE_SOURCE_GROUP;
            record.subject = chip::GroupIdFromNodeId(subject.subject);
            break;
        case chip::Access::AuthMode::kPase:
            /* Commands during commissioning are not traced (source_class has no PASE value). */
            s_pase_commands++;
            ESP_LOGI(TAG, "PASE command not traced, pase_commands=%" PRIu32, s_pase_commands);
            return;
        default:
            return;
        }

        const chip::FabricInfo *fabric = chip::Server::GetInstance().GetFabricTable().FindFabricWithIndex(subject.fabricIndex);
        if (fabric == nullptr) {
            s_unresolved_sources++;
            ESP_LOGE(TAG, "fabric index %u not found, command not traced (%" PRIu32 " so far)",
                     (unsigned)subject.fabricIndex, s_unresolved_sources);
            return;
        }

        record.fabric_index = subject.fabricIndex;
        record.compressed_fabric_id = fabric->GetCompressedFabricId();
        record.mono_ms = (uint32_t)(esp_timer_get_time() / 1000);
        record.pre_state = light_is_on();

        mRecord = record;
        mPending = true;
    }

    chip::DataModelCallbacks *mNext = nullptr;
    trace_record_t mRecord = {};
    bool mPending = false;
};

static SourceHook s_hook;

void app_source_hook_init()
{
    /* The Matter task reads the instance while it handles commands. */
    lock::ScopedChipStackLock lock(portMAX_DELAY);
    s_hook.Install();
}
