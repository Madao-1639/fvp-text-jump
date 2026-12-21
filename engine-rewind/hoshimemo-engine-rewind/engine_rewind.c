#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "snapshot_memory.h"
#include "chs_labels.h"

#include "rewind_core.h"

enum { LIMIT = SNAPSHOT_COUNT, FIRST_SLOT = FVP_RW_NATIVE_FIRST, LABEL_SIZE = 144 };
enum { HISTORY_INDEX = 0x6a49c4, HISTORY_ROWS = 0x6a49c8, PROJECT_PATH = 0x6a7e64 };
enum { CREATE_PENDING = 0xfc8, WRITE_PENDING = 0xfca, LOAD_PENDING = 0xfcb, SAVE_SLOT = 0xfcc };

typedef struct {
    unsigned sequence;
    wchar_t label[LABEL_SIZE];
} Point;

static RewindEngine native;
static const RewindHost *host;

static BOOL active_session(void) {
    return !host->active || host->active();
}

static Point points[LIMIT];
static unsigned last_sequence;
static int dirty_row = -1;
static unsigned load_in_flight;
static BOOL f7_down;
static BOOL ctrl_down;
static BOOL open_requested;
static BOOL trace;
static unsigned history_tags[100], clicked_tag;
static RewindLayout script;
static const ChsPair *label_map;
static unsigned label_count;

static wchar_t label_character(wchar_t c) {
    unsigned lo = 0, hi = label_count;
    while (lo < hi) {
        unsigned mid = lo + (hi - lo) / 2;
        if (label_map[mid].src < c) lo = mid + 1;
        else hi = mid;
    }
    return lo < label_count && label_map[lo].src == c ? label_map[lo].dst : c;
}

static void log_event(const char *event, unsigned sequence, unsigned value) {
    if (host->log) host->log(event, sequence, value);
}

static unsigned index_for(unsigned sequence) {
    return (sequence - 1) % LIMIT;
}

static void wide_label(wchar_t *out, const char *text) {
    if (!text || !*text) return;
    wchar_t converted[1024];
    int count = MultiByteToWideChar(label_map ? 932 : 936, 0, text, -1, converted, 1024);
    if (!count) {
        wcscpy(out, L"\uFF08\u53F0\u8BCD\u9884\u89C8\u4E0D\u53EF\u7528\uFF09");
        return;
    }
    unsigned length = 0;
    for (int i = 0; i < count - 1 && length < LABEL_SIZE - 1; ++i) {
        wchar_t c = label_character(converted[i]);
        if (c == L'&') c = L'\uFF06';
        if (c < L' ') c = L' ';
        out[length++] = c;
    }
    out[length] = 0;
}

static void __thiscall history_set(void *self, const Value *args) {
    if (!active_session()) {
        native.history(self, args);
        return;
    }
    unsigned char *engine = self;
    int row = *(int *)(engine + HISTORY_INDEX);
    if (args[0].type == 0) dirty_row = -1;
    if (args[0].type == 2 && args[0].value == 1) {
        dirty_row = row;
        if ((unsigned)row < ARRAYSIZE(history_tags)) history_tags[row] = 0;
    }
    native.history(self, args);
    // Let the engine serialize at its next VM yield, including under Ctrl.
    // Waiting for another render pass can let the next line replace this one.
    if (args[0].type == 2 && args[0].value == 1 && !load_in_flight &&
        !engine[LOAD_PENDING] && !engine[WRITE_PENDING])
        engine[CREATE_PENDING] = 1;
    if (args[0].type == 0) {
        int next = *(int *)(engine + HISTORY_INDEX);
        if ((unsigned)next < ARRAYSIZE(history_tags)) history_tags[next] = 0;
    }
    if (trace) log_event("history", args[0].type == 0 ? 99 : args[0].value, row);
}

// Read a VM table through its sorted integer keys. The VM getter also updates
// its table cursor, which a read performed between script instructions must preserve.
static int table_integer(unsigned char *engine, int global, int key) {
    const Value *globals = *(const Value **)(engine + 0x68dfbc);
    if (!globals || globals[global].type != 6) return -1;
    unsigned id = (unsigned)globals[global].value;
    if (id >= 256) return -1;
    unsigned char *table = engine + 0x6a4df0 + 20 * id;
    int cursor = *(int *)(table + 4);
    const Value *item = native.lookup(table, key);
    *(int *)(table + 4) = cursor;
    return item && item->type == 2 ? item->value : -1;
}

static unsigned char *active_fiber(unsigned char *engine) {
    int active = *(int *)(engine + 0x6a66d0);
    if ((unsigned)active >= 32) return NULL;
    return engine + 0x68dfc0 + active * 0xb28;
}

static int icon_row(unsigned char *engine) {
    HitTest test = native.test;
    for (int i = 0; i < 5; ++i) {
        int slot = table_integer(engine, script.slots, i);
        if (slot >= 0 && slot <= 5 &&
            (test(engine, 2510 + slot, 1) || test(engine, 2551 + slot, 1))) return i;
    }
    return -1;
}

static void __thiscall history_hit(void *self, const Value *args) {
    native.hit(self, args);
    if (!active_session()) return;
    if (args[0].type != 2 || args[0].value < 2516 || args[0].value > 2520) return;
    int row = args[0].value - 2516;
    unsigned char *fiber = active_fiber(self);
    if (!fiber || *(unsigned *)(fiber + 0x81c) != script.hits[row]) return;
    unsigned char *owner = *native.owner;
    if (!owner || !memory_enabled()) return;
    /* An icon sits outside the x range of the row plate's PrimHit.  Treat
       the icon as a hit on its row while hovering, not only while the left
       button is already down: the plate hit runs from mouse movement, and
       a click over the icon need not produce another hit pass.  Without
       this, g976 stays unset and the script's 0x8085C guard skips the
       InputGetDown handler entirely. */
    int icon = icon_row(self);
    if (icon >= 0) ((Value *)(fiber + 0x814))->type = icon == row;
}

// The script may reuse its selected row without running the hover routine.
// Dispatch at the row activation input read, which runs in either case.
static void __thiscall history_input(void *self, const Value *args) {
    native.input(self, args);
    if (!active_session()) return;
    unsigned char *engine = self;
    unsigned char *fiber = active_fiber(engine);
    if (!fiber || *(unsigned *)(fiber + 0x81c) != script.click) return;
    Value *input = (Value *)(fiber + 0x814);
    if (!(input->value & 4) || !memory_enabled()) return;
    Value *globals = *(Value **)(engine + 0x68dfbc);
    if (!globals) return;
    Value *selected = &globals[script.selected];
    /* Icons lie outside the row plate's hit rectangle, so hover may leave
       selected without a valid row.  Resolve the icon before requiring the
       selected row to be 1..5. */
    int icon = icon_row(engine);
    if (icon >= 0) {
        selected->type = 2;
        selected->value = icon + 1;
        return;
    }
    if (selected->type != 2 || selected->value < 1 || selected->value > 5) return;
    int slot = table_integer(engine, script.slots, selected->value - 1);
    if (slot < 0 || slot > 5) return;
    int age = table_integer(engine, script.ages, slot);
    int current = *(int *)(engine + HISTORY_INDEX);
    if ((unsigned)current >= 100 || (unsigned)age >= 100) return;
    unsigned tag = history_tags[(100 + current - age) % 100];
    input->value &= ~4;
    log_event("text-hit", tag, age);
    if (!tag) MessageBeep(MB_ICONINFORMATION);
    else if (!clicked_tag && !load_in_flight) clicked_tag = tag;
}

BOOL ordinary_history(char command, unsigned slot, const char *path) {
    char absolute[MAX_PATH];
    DWORD n = GetFullPathNameA(path, MAX_PATH, absolute, NULL);
    BOOL ok = n && n < MAX_PATH && memory_history(command, slot, absolute, history_tags);
    if (!ok) log_event("ordinary-history-failed", slot, command);
    return ok;
}

static void __thiscall snapshot_created(void *self) {
    native.capture(self);
    if (!active_session()) return;
    unsigned char *engine = self;
    int row = *(int *)(engine + HISTORY_INDEX);
    if (trace) log_event("serialized", row, dirty_row + 1);
    if (row < 0 || row >= 100 || row != dirty_row) return;
    dirty_row = -1;
    const HistoryRow *history = *(const HistoryRow **)(engine + HISTORY_ROWS);
    if (!history || !history[row].text || !*history[row].text) return;
    const Snapshot *snapshot = self;
    if (!snapshot->data || !snapshot->used || snapshot->used > snapshot->capacity ||
        snapshot->capacity > SNAPSHOT_MAX) return;
    if (memory_enabled()) {
        wchar_t label[LABEL_SIZE] = {0};
        wide_label(label, history[row].text);
        unsigned tag = memory_capture(label, snapshot->data, snapshot->capacity);
        history_tags[row] = tag;
        if (!tag || trace) log_event("memory-capture", tag, row);
        return;
    }
    if (!host->disk) return;
    unsigned sequence = last_sequence + 1;
    unsigned index = index_for(sequence);
    LARGE_INTEGER before, after, frequency;
    BOOL timing = trace && QueryPerformanceCounter(&before);
    if (!host->disk->write(index, snapshot)) {
        log_event("capture-write-failed", sequence, GetLastError());
        return;
    }
    if (timing && QueryPerformanceCounter(&after) && QueryPerformanceFrequency(&frequency))
        log_event("handoff-us", sequence, (unsigned)((after.QuadPart - before.QuadPart) * 1000000 / frequency.QuadPart));
    Point *point = &points[index];
    point->label[0] = 0;
    wide_label(point->label, history[row].text);
    point->sequence = sequence;
    last_sequence = sequence;
    if (trace) log_event("captured", sequence, FIRST_SLOT + index);
}

static unsigned select_point(HWND window) {
    HMENU menu = CreatePopupMenu();
    if (!menu) return 0;
    unsigned available = 0;
    for (unsigned age = 0; age < LIMIT && age < last_sequence; ++age) {
        unsigned sequence = last_sequence - age;
        unsigned index = index_for(sequence);
        const Point *point = &points[index];
        if (point->sequence != sequence || !host->disk->available(index)) continue;
        wchar_t item[LABEL_SIZE + 32];
        swprintf(item, LABEL_SIZE + 32, L"%u. %ls", age + 1, point->label);
        if (AppendMenuW(menu, MF_STRING, index + 1, item)) ++available;
    }
    if (!available) AppendMenuW(menu, MF_STRING | MF_GRAYED, 0,
                                L"\u6682\u65E0\u53EF\u56DE\u8DF3\u7684\u53F0\u8BCD");
    POINT mouse;
    GetCursorPos(&mouse);
    unsigned command = TrackPopupMenu(menu, TPM_RETURNCMD | TPM_NONOTIFY | TPM_RIGHTBUTTON,
                                      mouse.x, mouse.y, 0, window, NULL);
    DestroyMenu(menu);
    return command && command <= LIMIT ? points[command - 1].sequence : 0;
}

static void discard_future(unsigned sequence) {
    for (unsigned i = 0; i < LIMIT; ++i) {
        if (points[i].sequence <= sequence) continue;
        host->disk->discard(i);
        points[i].sequence = 0;
    }
    last_sequence = sequence;
}

static void __thiscall render_frame(void *self, int elapsed, int flags) {
    unsigned char *engine = self;
    static int pending_restore = -1;
    if (!active_session() && !load_in_flight) {
        native.render(self, elapsed, flags);
        return;
    }
    if (pending_restore >= 0 && !engine[LOAD_PENDING]) {
        char path[MAX_PATH];
        const char *directory = *(const char **)(engine + PROJECT_PATH);
        int n = directory ? snprintf(path, sizeof path, "%s/save/s%03d.bin", directory, pending_restore) : -1;
        if (n <= 0 || n >= MAX_PATH || !ordinary_history('L', pending_restore, path)) {
            memset(history_tags, 0, sizeof history_tags);
            memory_clear_timeline();
        }
        pending_restore = -1;
    }
    native.render(self, elapsed, flags);
    if (engine[LOAD_PENDING] && !load_in_flight) {
        unsigned slot = *(unsigned *)(engine + SAVE_SLOT);
        pending_restore = slot < 800 ? (int)slot : -1;
        memset(history_tags, 0, sizeof history_tags);
        clicked_tag = 0;
        dirty_row = -1;
    }
    if (load_in_flight && !engine[LOAD_PENDING]) {
        memory_finish_load();
        if (memory_enabled()) memory_branch(load_in_flight);
        else discard_future(load_in_flight);
        for (unsigned i = 0; i < ARRAYSIZE(history_tags); ++i)
            if (history_tags[i] > load_in_flight) history_tags[i] = 0;
        log_event("load-processed", load_in_flight, 0);
        load_in_flight = 0;
    }
    HWND foreground = GetForegroundWindow();
    DWORD pid = 0;
    GetWindowThreadProcessId(foreground, &pid);
    BOOL active = foreground && pid == GetCurrentProcessId();
    SHORT key = GetAsyncKeyState(VK_F7);
    if (!active) open_requested = FALSE;
    else if (!f7_down && (key & 0x8001)) open_requested = TRUE;
    f7_down = (key & 0x8000) != 0;
    BOOL ctrl = active && (GetAsyncKeyState(VK_CONTROL) & 0x8000) != 0;
    BOOL ctrl_released = active && ctrl_down && !ctrl;
    ctrl_down = ctrl;
    if (engine[CREATE_PENDING] || engine[WRITE_PENDING] || engine[LOAD_PENDING]) return;

    // Keep a request to open the menu across the frame that captures the latest line.
    if (!clicked_tag && dirty_row >= 0 && *(int *)(engine + HISTORY_INDEX) == dirty_row) {
        engine[CREATE_PENDING] = 1;
        if (trace) log_event("scheduled", dirty_row, ctrl_released);
        return;
    }
    if (open_requested || clicked_tag) {
        open_requested = FALSE;
        unsigned sequence = clicked_tag;
        clicked_tag = 0;
        BOOL memory = memory_enabled();
        if (!memory && !host->disk) return;
        if (!sequence) sequence = memory ? memory_select(foreground) : select_point(foreground);
        if (sequence && (memory ? memory_prepare_load(sequence) :
                                  host->disk->available(index_for(sequence)))) {
            if (host->stage_load && !host->stage_load()) {
                memory_finish_load();
                log_event("load-staging-failed", sequence, 0);
                return;
            }
            // The VM has yielded. Queue the same slot read used by the native Load callback.
            unsigned slot = memory ? FIRST_SLOT : FIRST_SLOT + index_for(sequence);
            *(unsigned *)(engine + SAVE_SLOT) = slot;
            engine[LOAD_PENDING] = 1;
            dirty_row = -1;
            load_in_flight = sequence;
            log_event("load-queued", sequence, slot);
        } else if (sequence) {
            log_event("load-unavailable", sequence, 0);
            MessageBeep(MB_ICONINFORMATION);
        }
    }
}

const RewindCallbacks *rewind_init(RewindEngine engine, const RewindProfile *profile,
                                   const RewindLayout *layout,
                                   const RewindHost *adapter, BOOL tracing) {
    static const RewindCallbacks callbacks = {
        history_input, history_hit, history_set, render_frame, snapshot_created
    };
    if (!rewind_layout_valid(profile, layout) || !adapter || host || !engine.input || !engine.hit ||
        !engine.history || !engine.render || !engine.capture || !engine.lookup ||
        !engine.test || !engine.owner) return NULL;
    native = engine;
    host = adapter;
    trace = tracing;
    script = *layout;
    if (profile->labels == LABEL_MAIN) {
        label_map = chs_main;
        label_count = ARRAYSIZE(chs_main);
    } else if (profile->labels == LABEL_FINALE) {
        label_map = chs_finale;
        label_count = ARRAYSIZE(chs_finale);
    }
    return &callbacks;
}
