// Which parked conversations a debounced chat save may skip comparing in full
// (src/ui/copilot/chat_message_snapshot.h). Skipping wrongly delays a transcript write.

#include "core/app_state.h"
#include "ui/copilot/chat_message_snapshot.h"

#include <iostream>

using namespace ui::chat_persistence;

static int failures = 0;
static void check(bool ok, const char* what) {
    if (ok) return;
    std::cerr << "FAIL: " << what << "\n";
    ++failures;
}

static SessionSnapshot snapshotOf(const std::vector<ChatMsg>& msgs) {
    SessionSnapshot s;
    for (const auto& m : msgs) s.messages.push_back(std::make_shared<MessageSnapshot>(m));
    s.checkedData = msgs.data();
    s.encode = [] { return std::make_shared<const std::string>(); };
    return s;
}

int main() {
    std::vector<ChatMsg> msgs(2);
    msgs[0].fromUser = true;
    msgs[0].text = "make a bracket";
    msgs[1].text = "done";
    msgs[1].activity.resize(1);
    check(!mayDiffer(snapshotOf(msgs), msgs), "an untouched conversation is skippable");
    check(mayDiffer(SessionSnapshot{}, msgs), "a conversation never saved is not skippable");

    const auto edited = [&](const char* what, auto edit) {
        auto live = msgs;
        auto cached = snapshotOf(msgs);
        edit(live);
        cached.checkedData = live.data();   // isolate the edit from the buffer check
        check(mayDiffer(cached, live), what);
    };
    edited("appended message", [](auto& m) { m.emplace_back(); });
    edited("removed message", [](auto& m) { m.pop_back(); });
    edited("event-seam revision", [](auto& m) { ++m[1].revision; });
    edited("running message", [](auto& m) { m[1].running = true; });
    edited("grown text", [](auto& m) { m[1].text += "!"; });
    edited("new activity row", [](auto& m) { m[1].activity.emplace_back(); });
    edited("new question batch", [](auto& m) { m[1].asks.emplace_back(); });
    edited("steer state", [](auto& m) { ++m[0].steerState; });
    {
        const auto moved = msgs;
        check(mayDiffer(snapshotOf(msgs), moved), "a reallocated transcript is not skippable");
    }
    {
        auto cached = snapshotOf(msgs);
        cached.encode = nullptr;
        check(mayDiffer(cached, msgs), "a snapshot whose encoder was dropped is not skippable");
    }
    {
        // A same-size in-place edit is the documented blind spot of mayDiffer; the full
        // comparison the save still owes the conversation must see it.
        auto live = msgs;
        live[1].text = "gone";
        const auto cached = snapshotOf(msgs);
        check(!sameMessage(cached.messages[1]->source, live[1]), "full comparison sees the edit");
    }
    if (!failures) std::cout << "chat_message_snapshot: all checks passed\n";
    return failures ? 1 : 0;
}
