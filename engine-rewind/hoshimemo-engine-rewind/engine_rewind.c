#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "snapshot_memory.h"
#include "chs_labels.h"

#ifndef FVP_RW_ENGINE_EXE
#define FVP_RW_ENGINE_EXE "Hoshimemo_HD.exe"
#endif

enum { LIMIT = SNAPSHOT_COUNT, FIRST_SLOT = FVP_RW_NATIVE_FIRST, LABEL_SIZE = 144 };
enum { HISTORY_INDEX = 0x6a49c4, HISTORY_ROWS = 0x6a49c8, PROJECT_PATH = 0x6a7e64 };
enum { CREATE_PENDING = 0xfc8, WRITE_PENDING = 0xfca, LOAD_PENDING = 0xfcb, SAVE_SLOT = 0xfcc };

typedef struct {
    uint8_t type;
    uint8_t padding[3];
    int value;
} Value;

typedef struct {
    const char *speaker;
    const char *text;
    int voice;
} HistoryRow;

typedef struct {
    const void *data;
    DWORD capacity;
    DWORD used;
} Snapshot;

typedef struct {
    unsigned sequence;
    wchar_t label[LABEL_SIZE];
} Point;

typedef void (__thiscall *Syscall)(void *, const Value *);
typedef void (__thiscall *CreateSnapshot)(void *);
typedef void (__thiscall *RenderFrame)(void *, int, int);
typedef enum { RELATIVE_CALL, FUNCTION_POINTER } PatchKind;

typedef struct {
    unsigned offset;
    unsigned original;
    const void *replacement;
    PatchKind kind;
} Patch;

HANDLE WINAPI rw_open(LPCSTR, DWORD, DWORD, LPSECURITY_ATTRIBUTES, DWORD, DWORD, HANDLE);
BOOL WINAPI rw_close(HANDLE);
HANDLE WINAPI rw_find(LPCSTR, LPWIN32_FIND_DATAA);
BOOL WINAPI rw_delete(LPCSTR);

static unsigned char *image;
static Point points[LIMIT];
static unsigned last_sequence;
static int dirty_row = -1;
static unsigned load_in_flight;
static BOOL f7_down;
static BOOL ctrl_down;
static BOOL open_requested;
static BOOL trace;
static unsigned history_tags[100], clicked_tag;
static unsigned first_row_pc, activate_pc;
static int display_global, age_global;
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
    FILE *log = fopen(".rwbench\\engine.log", "a");
    if (!log) return;
    fprintf(log, "%s %u %u\n", event, sequence, value);
    fclose(log);
}

static unsigned index_for(unsigned sequence) {
    return (sequence - 1) % LIMIT;
}

static BOOL snapshot_path(char path[MAX_PATH], unsigned index) {
    unsigned char *owner = *(unsigned char **)(image + 0x81368);
    if (!owner) return FALSE;
    const char *directory = *(const char **)(owner + PROJECT_PATH);
    if (!directory) return FALSE;
    int count = snprintf(path, MAX_PATH, "%s/save/s%03u.bin", directory, FIRST_SLOT + index);
    return count > 0 && count < MAX_PATH;
}

static BOOL point_available(unsigned index) {
    if (memory_enabled()) return memory_size(index) != 0;
    char path[MAX_PATH];
    WIN32_FIND_DATAA entry;
    if (!snapshot_path(path, index)) return FALSE;
    HANDLE found = rw_find(path, &entry);
    if (found == INVALID_HANDLE_VALUE) return FALSE;
    FindClose(found);
    return entry.nFileSizeLow > 0 && entry.nFileSizeHigh == 0;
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
    unsigned char *engine = self;
    int row = *(int *)(engine + HISTORY_INDEX);
    if (args[0].type == 0) dirty_row = -1;
    if (args[0].type == 2 && args[0].value == 1) {
        dirty_row = row;
        if ((unsigned)row < ARRAYSIZE(history_tags)) history_tags[row] = 0;
    }
    ((Syscall)(image + 0x3a5e0))(self, args);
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
    typedef Value *(__thiscall *Lookup)(void *, int);
    const Value *item = ((Lookup)(image + 0x44510))(table, key);
    *(int *)(table + 4) = cursor;
    return item && item->type == 2 ? item->value : -1;
}

static unsigned char *active_fiber(unsigned char *engine) {
    int active = *(int *)(engine + 0x6a66d0);
    return engine + 0x68dfc0 + active * 0xb28;
}

static int icon_row(unsigned char *engine) {
    typedef int (__thiscall *HitTest)(void *, int, int);
    HitTest test = (HitTest)(image + 0x3b8d0);
    for (int i = 0; i < 5; ++i) {
        int slot = table_integer(engine, display_global, i);
        if (slot >= 0 && slot <= 5 &&
            (test(engine, 2510 + slot, 1) || test(engine, 2551 + slot, 1))) return i;
    }
    return -1;
}

static void __thiscall history_hit(void *self, const Value *args) {
    ((Syscall)(image + 0x3b9c0))(self, args);
    if (args[0].type != 2 || args[0].value < 2516 || args[0].value > 2520) return;
    int row = args[0].value - 2516;
    unsigned char *fiber = active_fiber(self);
    if (*(unsigned *)(fiber + 0x81c) != first_row_pc + 40u * row) return;
    unsigned char *owner = *(unsigned char **)(image + 0x81368);
    if (!owner || !(*(unsigned *)(owner + 0x43c) & 4u) || !memory_enabled()) return;
    int icon = icon_row(self);
    if (icon >= 0) ((Value *)(fiber + 0x814))->type = icon == row;
}

// The script may reuse its selected row without running the hover routine.
// Dispatch at the row activation input read, which runs in either case.
static void __thiscall history_input(void *self, const Value *args) {
    ((Syscall)(image + 0x37750))(self, args);
    unsigned char *engine = self;
    unsigned char *fiber = active_fiber(engine);
    if (*(unsigned *)(fiber + 0x81c) != activate_pc) return;
    Value *input = (Value *)(fiber + 0x814);
    if (!(input->value & 4) || !memory_enabled()) return;
    Value *globals = *(Value **)(engine + 0x68dfbc);
    Value *selected = &globals[display_global - 11];
    if (selected->type != 2 || selected->value < 1 || selected->value > 5) return;
    int icon = icon_row(engine);
    if (icon >= 0) {
        selected->value = icon + 1;
        return;
    }
    int slot = table_integer(engine, display_global, selected->value - 1);
    if (slot < 0 || slot > 5) return;
    int age = table_integer(engine, age_global, slot);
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

static BOOL capture_snapshot(unsigned index, const Snapshot *snapshot) {

    char path[MAX_PATH];
    if (!snapshot_path(path, index)) return FALSE;
    HANDLE file = rw_open(path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    DWORD written = 0;
    BOOL success = WriteFile(file, snapshot->data, snapshot->capacity, &written, NULL) &&
                   written == snapshot->capacity;
    return rw_close(file) && success;
}

static void __thiscall snapshot_created(void *self) {
    ((CreateSnapshot)(image + 0x3de90))(self);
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
    unsigned sequence = last_sequence + 1;
    unsigned index = index_for(sequence);
    LARGE_INTEGER before, after, frequency;
    BOOL timing = trace && QueryPerformanceCounter(&before);
    if (!capture_snapshot(index, snapshot)) {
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
        if (point->sequence != sequence || !point_available(index)) continue;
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
        if (memory_enabled()) memory_discard(i);
        else {
            char path[MAX_PATH];
            if (snapshot_path(path, i)) rw_delete(path);
        }
        points[i].sequence = 0;
    }
    last_sequence = sequence;
}

static void __thiscall render_frame(void *self, int elapsed, int flags) {
    unsigned char *engine = self;
    static int pending_restore = -1;
    if (pending_restore >= 0 && !engine[LOAD_PENDING]) {
        char path[MAX_PATH];
        const char *directory = *(const char **)(engine + PROJECT_PATH);
        int n = directory ? snprintf(path, sizeof path, "%s/save/s%03d.bin", directory, pending_restore) : -1;
        if (n > 0 && n < MAX_PATH) ordinary_history('L', pending_restore, path);
        pending_restore = -1;
    }
    ((RenderFrame)(image + 0x38d20))(self, elapsed, flags);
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
        if (!sequence) sequence = memory_enabled() ? memory_select(foreground) : select_point(foreground);
        if (sequence && (memory_enabled() ? memory_prepare_load(sequence) :
                                           point_available(index_for(sequence)))) {
            // The VM has yielded. Queue the same slot read used by the native Load callback.
            unsigned slot = memory_enabled() ? FIRST_SLOT : FIRST_SLOT + index_for(sequence);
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

static BOOL install_hooks(void) {
    if (!_stricmp(FVP_RW_ENGINE_EXE, "Hoshimemo_HD.exe")) {
        first_row_pc = 0x805cc; activate_pc = 0x808e5; display_global = 987; age_global = 984;
    } else if (!_stricmp(FVP_RW_ENGINE_EXE, "HoshimemoEH_HD.exe")) {
        first_row_pc = 0x8614d; activate_pc = 0x86466; display_global = 988; age_global = 985;
    } else if (!_stricmp(FVP_RW_ENGINE_EXE, "iroseka_HD.exe")) {
        first_row_pc = 0x69162; activate_pc = 0x6947b; display_global = 929; age_global = 926;
    } else if (!_stricmp(FVP_RW_ENGINE_EXE, "irohika_HD.exe")) {
        first_row_pc = 0x7976a; activate_pc = 0x79a83; display_global = 1041; age_global = 1038;
    } else if (!_stricmp(FVP_RW_ENGINE_EXE, "akaseka_HD.exe")) {
        first_row_pc = 0x79fb8; activate_pc = 0x7a2d1; display_global = 1070; age_global = 1067;
    } else if (!_stricmp(FVP_RW_ENGINE_EXE, "WhiteEternity_FHD.exe")) {
        label_map = chs_main; label_count = ARRAYSIZE(chs_main);
        first_row_pc = 0x9f6c8; activate_pc = 0x9f9e1; display_global = 0x4de; age_global = 0x4db;
    } else if (!_stricmp(FVP_RW_ENGINE_EXE, "AstralAir_FHD_Finale.exe")) {
        label_map = chs_finale; label_count = ARRAYSIZE(chs_finale);
        first_row_pc = 0xbd8bf; activate_pc = 0xbdbd8; display_global = 0x522; age_global = 0x51f;
    } else return FALSE;
    const Patch patches[] = {
        {0x3fd7f, 0x437750, history_input, FUNCTION_POINTER},
        {0x403f6, 0x43b9c0, history_hit, FUNCTION_POINTER},
        {0x3fca3, 0x43a5e0, history_set, FUNCTION_POINTER},
        {0x3f796, 0x438d20, render_frame, RELATIVE_CALL},
        {0x3f7d3, 0x43de90, snapshot_created, RELATIVE_CALL},
    };
    if ((uintptr_t)image != 0x400000) return FALSE;
    for (unsigned i = 0; i < ARRAYSIZE(patches); ++i) {
        const Patch *patch = &patches[i];
        const unsigned char *site = image + patch->offset;
        uint32_t current;
        memcpy(&current, site, sizeof current);
        if (patch->kind == RELATIVE_CALL) {
            if (site[-1] != 0xe8) return FALSE;
            current += (uintptr_t)(site + 4);
        } else if ((site[-1] & 0xf8) != 0xb8) {
            return FALSE;
        }
        if (current != patch->original) return FALSE;
    }
    DWORD permissions[ARRAYSIZE(patches)];
    unsigned writable = 0;
    for (; writable < ARRAYSIZE(patches); ++writable) {
        if (!VirtualProtect(image + patches[writable].offset, 4, PAGE_EXECUTE_READWRITE,
                            &permissions[writable])) break;
    }
    BOOL installed = writable == ARRAYSIZE(patches);
    if (installed) {
        for (unsigned i = 0; i < ARRAYSIZE(patches); ++i) {
            const Patch *patch = &patches[i];
            unsigned char *site = image + patch->offset;
            uint32_t value = (uintptr_t)patch->replacement;
            if (patch->kind == RELATIVE_CALL) value -= (uintptr_t)(site + 4);
            memcpy(site, &value, sizeof value);
        }
        FlushInstructionCache(GetCurrentProcess(), image, 0x5d000);
    }
    while (writable) {
        --writable;
        DWORD old;
        VirtualProtect(image + patches[writable].offset, 4, permissions[writable], &old);
    }
    return installed;
}

BOOL WINAPI DllMain(HINSTANCE library, DWORD reason, LPVOID reserved) {
    (void)library;
    (void)reserved;
    if (reason != DLL_PROCESS_ATTACH) return TRUE;
    char root[MAX_PATH], executable[MAX_PATH], expected[MAX_PATH];
    DWORD size = GetEnvironmentVariableA("FVP_BENCH_ROOT", root, MAX_PATH);
    if (!size || size >= MAX_PATH - sizeof(FVP_RW_ENGINE_EXE)) return FALSE;
    snprintf(expected, MAX_PATH, "%s\\%s", root, FVP_RW_ENGINE_EXE);
    size = GetModuleFileNameA(NULL, executable, MAX_PATH);
    if (!size || size >= MAX_PATH || _stricmp(executable, expected)) return FALSE;
    char flag[4];
    trace = GetEnvironmentVariableA("FVP_ENGINE_TRACE", flag, sizeof flag) == 1 && flag[0] == '1';
    image = (unsigned char *)GetModuleHandleW(NULL);
    return install_hooks();
}
