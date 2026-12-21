/* Only for the pinned 32-bit Steam HD engine and the beta.2 base scn.hcb.
   PostInit runs after VM registration. Bind the existing history records,
   leaving their startup constructors and global Windows file APIs alone. */
#include "plugin.h"
#include "snapshot_memory.h"
#include <stdio.h>
#include <string.h>

enum { PROJECT_PATH = 0x6a7e64, SLOT = 0xfcc, API_COUNT = 148 };
typedef struct {
    const char *name;
    int argc;
    const void *callback;
    int adjust;
} VmCall;

typedef void (__thiscall *SlotFile)(void *, const char *);
typedef void (__thiscall *DropSlot)(void *, int);

static unsigned char *game_image;
static unsigned char *engine;
static PortLog logger;
static void *staged;
static DWORD staged_size;

static void log_event(const char *event, unsigned tag, unsigned value) {
    char msg[120];
    snprintf(msg, sizeof msg, "%s %u %u", event, tag, value);
    logger(strstr(event, "failed") ? HOSHI_LOG_WARN : HOSHI_LOG_INFO, msg);
}

static BOOL stage_load(void) {
    return !staged && memory_copy_load(&staged, &staged_size);
}

static const RewindHost host = {
    .active = steam_active, .stage_load = stage_load, .log = log_event
};

/* The engine normally reads a save into a GetProcessHeap buffer here and
   resets its own read cursor afterwards. Transfer the preallocated buffer
   only during a rewind. Never open or create an on-disk rewind slot. */
static void __thiscall read_slot(void *self, const char *path) {
    if (staged && self == engine && *(DWORD *)(engine + SLOT) == FVP_RW_NATIVE_FIRST) {
        Snapshot *target = self;
        if (target->data) HeapFree(GetProcessHeap(), 0, (void *)target->data);
        target->data = staged;
        target->capacity = staged_size;
        staged = NULL;
        staged_size = 0;
        return;
    }
    ((SlotFile)(game_image + 0x344c0))(self, path);
}

static void __thiscall write_slot(void *self, const char *path) {
    unsigned slot = *(DWORD *)(engine + SLOT);
    BOOL track = self == engine && slot < 800 && steam_active() &&
                 ordinary_history('B', slot, path);
    ((SlotFile)(game_image + 0x33fb0))(self, path);
    if (track && steam_active()) ordinary_history('S', slot, path);
}

static void __thiscall drop_slot(void *self, int slot) {
    ((DropSlot)(game_image + 0x384d0))(self, slot);
    if ((unsigned)slot >= 800 || !steam_active()) return;
    const char *root = *(const char **)(engine + PROJECT_PATH);
    char path[MAX_PATH];
    int n = root ? snprintf(path, sizeof path, "%s/save/s%03d.bin", root, slot) : -1;
    if (n > 0 && n < MAX_PATH) ordinary_history('X', slot, path);
}

typedef struct {
    unsigned site, target;
    const void *callback;
} GameCall;

/* Verify the host restored its one-shot render call and nobody else owns
   any selected site. No partial activation if any check/protection fails. */
static BOOL calls_match(const unsigned char *base, const GameCall *calls, size_t count) {
    for (size_t i = 0; i < count; ++i) {
        const GameCall *c = &calls[i];
        uint32_t displacement;
        if (base[c->site] != 0xe8) return FALSE;
        memcpy(&displacement, base + c->site + 1, 4);
        if (c->site + 5u + displacement != c->target) return FALSE;
    }
    return TRUE;
}

static BOOL accessible(const void *p, size_t bytes, BOOL writable) {
    MEMORY_BASIC_INFORMATION area;
    if (!p || !VirtualQuery(p, &area, sizeof area) || area.State != MEM_COMMIT ||
        (area.Protect & (PAGE_GUARD | PAGE_NOACCESS))) return FALSE;
    if (writable && !(area.Protect & (PAGE_READWRITE | PAGE_EXECUTE_READWRITE))) return FALSE;
    size_t offset = (uintptr_t)p - (uintptr_t)area.BaseAddress;
    return offset <= area.RegionSize && bytes <= area.RegionSize - offset;
}

static BOOL vm_matches(unsigned char *base, VmCall **out) {
    /* Validate by script syscall index, name, arity and registered callback.
       These three functions appear in both scripts, but the active Chinese
       script has already passed an independent full-file identity check. */
    static const struct { int index, argc; unsigned target; const char *name; } expected[] = {
        {31, 0, 0x37750, "InputGetDown"},
        {76, 2, 0x3b9c0, "PrimHit"},
        {26, 2, 0x3a5e0, "HistorySet"},
    };
    unsigned char *vm = *(unsigned char **)(base + 0x81368);
    if (vm) vm += 0x45C; /* engine object is the +0x45C subobject of G */
    if (!vm || !accessible(vm + 0x6a66ec, 8, FALSE) ||
        *(int *)(vm + 0x6a66ec) != API_COUNT) return FALSE;
    VmCall **api = *(VmCall ***)(vm + 0x6a66f0);
    if (!accessible(api, API_COUNT * sizeof *api, FALSE)) return FALSE;
    for (unsigned i = 0; i < ARRAYSIZE(expected); ++i) {
        VmCall *item = api[expected[i].index];
        size_t len = strlen(expected[i].name) + 1;
        if (!accessible(item, sizeof *item, TRUE) ||
            !accessible(item->name, len, FALSE) || memcmp(item->name, expected[i].name, len) ||
            item->argc != expected[i].argc || item->adjust != 0 ||
            item->callback != base + expected[i].target) return FALSE;
        out[i] = item;
    }
    engine = vm;
    return TRUE;
}

BOOL steam_attach(unsigned char *base, const wchar_t *game, PortLog log) {
    if (base[0x4d0df] != 0xa8 || memcmp(base + 0x5dbb4, "scn.hcb", 8)) {
        log(HOSHI_LOG_ERROR, "E10 Chinese script/encoding not active. Skipped.");
        return FALSE;
    }
    game_image = base;
    logger = log;
    GameCall calls[] = {
        {0x3f795, 0x38d20, NULL},
        {0x3f7d2, 0x3de90, NULL},
        {0x3eed7, 0x344c0, read_slot},
        {0x3f821, 0x33fb0, write_slot},
        {0x3d350, 0x384d0, drop_slot},
        {0x3d7b4, 0x384d0, drop_slot},
    };
    VmCall *vm[3];
    if (!vm_matches(base, vm)) {
        log(HOSHI_LOG_ERROR, "E11 History callbacks unavailable or already in use. Skipped.");
        return FALSE;
    }
    if (!calls_match(base, calls, ARRAYSIZE(calls))) {
        log(HOSHI_LOG_ERROR, "E12 Game callback conflict. Rewind disabled.");
        return FALSE;
    }
    if (!steam_start(game, log)) {
        log(HOSHI_LOG_ERROR, "E13 Snapshot service unavailable. Check runtime and local profile access.");
        return FALSE;
    }
    RewindLayout layout;
    const RewindCallbacks *core = NULL;
    if (memory_read_layout(&layout, sizeof layout))
        core = rewind_init(rewind_bindings(base), rewind_profile("Hoshimemo_HD.exe"), &layout, &host, FALSE);
    if (!core) {
        steam_cancel();
        log(HOSHI_LOG_ERROR, "E15 Unverified HCB history layout. Rewind disabled.");
        return FALSE;
    }
    log(HOSHI_LOG_INFO, layout.route == 1 ? "LOG layout: dynamic" : "LOG layout: fixed");
    calls[0].callback = core->render;
    calls[1].callback = core->capture;
    /* The six sites are confined to these three pages of this game. */
    const unsigned pages[] = {0x3d000, 0x3e000, 0x3f000};
    DWORD flags[ARRAYSIZE(pages)];
    unsigned enabled = 0;
    for (; enabled < ARRAYSIZE(pages); ++enabled) {
        if (!VirtualProtect(base + pages[enabled], 4096, PAGE_EXECUTE_READWRITE, &flags[enabled]))
            break;
    }
    BOOL ok = enabled == ARRAYSIZE(pages) && steam_active() && vm_matches(base, vm) &&
              calls_match(base, calls, ARRAYSIZE(calls));
    if (ok) {
        for (size_t i = 0; i < ARRAYSIZE(calls); ++i) {
            unsigned char *site = base + calls[i].site + 1;
            uint32_t relative = (uintptr_t)calls[i].callback - (uintptr_t)(site + 4);
            memcpy(site, &relative, 4);
        }
        FlushInstructionCache(GetCurrentProcess(), base + 0x3d000, 0x3000);
        vm[0]->callback = core->input;
        vm[1]->callback = core->hit;
        vm[2]->callback = core->history;
    }
    while (enabled) {
        --enabled;
        DWORD old;
        if (!VirtualProtect(base + pages[enabled], 4096, flags[enabled], &old))
            log(HOSHI_LOG_WARN, "W14 Could not restore page flags.");
    }
    if (!ok) {
        steam_cancel();
        log(HOSHI_LOG_ERROR, "E14 Activation cancelled. Original callbacks preserved.");
    }
    return ok;
}
