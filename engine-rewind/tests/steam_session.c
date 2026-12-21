/* Synthetic FVP host. No game code, script, window or physical user save. */
#include "plugin.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "check failed at %d: %s\n", __LINE__, #x); \
    exit(1); } } while (0)

/* Compile the shipping service client and slot adapter in this test unit so
   the test can observe their private lifetime and transfer of ownership. */
#include "service_client.c"
#include "steam_adapter.c"

/* The beta.2 host keeps a parent pointer in the image, not the VM itself. */
enum { ENGINE_OFFSET = 0x45c };
static unsigned char *parent;
static int pages;
static unsigned select_page(HMENU menu, HWND owner) {
    (void)owner;
    ++pages;
    if (pages == 1) {
        CHECK(GetMenuItemCount(menu) == 33 && GetMenuItemID(menu, 32) == 33);
        return 33;
    }
    CHECK(pages == 2 && GetMenuItemCount(menu) == 9 && GetMenuItemID(menu, 8) == 34);
    return 1;
}
#define TrackPopupMenu(m,flags,x,y,r,window,rect) select_page((m), (window))
#include "snapshot_memory.c"
#undef TrackPopupMenu

static Value globals[1000];
static HistoryRow rows[100];
static int pressed;
static unsigned errors;
static int last_error;
static unsigned char *fiber;
static const RewindCallbacks *callbacks;
static const RewindProfile *profile;
static RewindLayout test_layout = {1, 3067, {400, 445, 490, 535, 580}, 800, 964, 987, 984};

static void __cdecl report(int level, const char *s) {
    if (level >= HOSHI_LOG_WARN) {
        ++errors;
        if (s[0] == 'E') last_error = atoi(s+1);
    }
}
static void __thiscall mock_input(void *self, const Value *args) {
    (void)self; (void)args;
    *(Value *)(fiber + 0x814) = (Value){.type = 2, .value = 4};
}
static void __thiscall mock_syscall(void *self, const Value *args) {
    (void)self; (void)args;
}
static void __thiscall mock_capture(void *self) { (void)self; }
static void __thiscall mock_render(void *self, int elapsed, int flags) {
    (void)self; (void)elapsed; (void)flags;
}
static Value *__thiscall lookup(void *table, int key) {
    static Value v = {.type = 2};
    *(int *)((char *)table + 4) = 999;
    v.value = table == engine + 0x6a4df0 ? key : 1;
    return &v;
}
static int __thiscall hit_test(void *self, int id, int flag) {
    (void)self; (void)flag;
    return id == pressed;
}
static void frame(void) { ((RenderFrame)callbacks->render)(engine, 0, 0); }

static void check_registration(const wchar_t *root, int failure) {
    /* This is data only. Verify activation in a standalone test process.
       No bytes from a game are mapped and no call site is executed. */
    unsigned char *base = VirtualAlloc(NULL, 0x82000, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    CHECK(base);
    VmCall entries[] = {
        {"InputGetDown", 0, base + 0x37750, 0},
        {"PrimHit", 2, base + 0x3b9c0, 0},
        {"HistorySet", 2, base + 0x3a5e0, 0}
    };
    VmCall *api[API_COUNT] = {[31] = entries, [76] = entries+1, [26] = entries+2};
    VmCall *result[3];
    CHECK(!vm_matches(base, result));
    *(unsigned char **)(base + 0x81368) = parent;
    *(int *)(engine + 0x6a66ec) = API_COUNT;
    *(VmCall ***)(engine + 0x6a66f0) = api;
    CHECK(vm_matches(base, result) && result[2] == entries+2);
    CHECK(engine == parent + ENGINE_OFFSET);
    entries[1].callback = NULL;
    CHECK(!vm_matches(base, result) && entries[0].callback == base + 0x37750);
    const GameCall call = {128, 100, NULL};
    uint32_t rel = call.target - call.site - 5;
    memcpy(base + call.site + 1, &rel, 4);
    base[128] = 0xe8;
    CHECK(calls_match(base, &call, 1));
    ++base[129];
    CHECK(!calls_match(base, &call, 1));
    entries[1].callback = base + 0x3b9c0;
    base[0x4d0df] = 0xa8;
    memcpy(base + 0x5dbb4, "scn.hcb", 8);
    const GameCall original[] = {
        {0x3f795, 0x38d20, NULL}, {0x3f7d2, 0x3de90, NULL}, {0x3eed7, 0x344c0, NULL},
        {0x3f821, 0x33fb0, NULL}, {0x3d350, 0x384d0, NULL}, {0x3d7b4, 0x384d0, NULL}
    };
    for (unsigned i = 0; i < ARRAYSIZE(original); ++i) {
        uint32_t delta = original[i].target - original[i].site - 5;
        base[original[i].site] = 0xe8;
        memcpy(base + original[i].site + 1, &delta, 4);
    }
    if (failure == 10) base[0x4d0df] = 0xa4;
    if (failure == 11) entries[2].argc = 1;
    if (failure == 12) base[0x3d7b4] = 0;
    unsigned char saved[0x3000];
    memcpy(saved, base + 0x3d000, sizeof saved);
    BOOL ok = steam_attach(base, root, report);
    if (failure) {
        CHECK(!ok && last_error == failure);
        if (failure == 15)
            CHECK(child && WaitForSingleObject(child, 5000) == WAIT_OBJECT_0);
        else
            CHECK(!child);
        CHECK(!memcmp(saved, base + 0x3d000, sizeof saved));
        CHECK(entries[0].callback == base + 0x37750 && entries[1].callback == base + 0x3b9c0 &&
              entries[2].callback == base + 0x3a5e0);
    } else {
        CHECK(ok && !errors && steam_active() && !vm_matches(base, result));
        CHECK(entries[0].callback != base + 0x37750 && entries[1].callback != base + 0x3b9c0 &&
              entries[2].callback != base + 0x3a5e0);
        for (unsigned i = 0; i < ARRAYSIZE(original); ++i) {
            MEMORY_BASIC_INFORMATION area;
            CHECK(!calls_match(base, &original[i], 1));
            CHECK(VirtualQuery(base + original[i].site, &area, sizeof area));
            CHECK(area.Protect == PAGE_READWRITE);
        }
        steam_cancel();
        CHECK(WaitForSingleObject(child, 5000) == WAIT_OBJECT_0);
    }
    CHECK(VirtualFree(base, 0, MEM_RELEASE));
    printf("32-bit adapter activation %d OK\n", failure);
}

static void capture_line(int n) {
    unsigned i = (n - 1) % 100;
    *(int *)(engine + 0x6a49c4) = i;
    rows[i].text = "duplicate label";
    Value args[] = {{.type = 2, .value = 1}, {0}};
    ((Syscall)callbacks->history)(engine, args);
    CHECK(engine[0xfc8]);
    engine[0xfc8] = 0;
    Snapshot *snap = (Snapshot *)engine;
    if (!snap->data) snap->data = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, 8192);
    CHECK(snap->data);
    snap->used = snap->capacity = 8192;
    *(int *)snap->data = n;
    ((CreateSnapshot)callbacks->capture)(engine);
}

static void exercise_history(void) {
    CHECK(memory_select(NULL) == 8 && pages == 2);
    Value *input = (Value *)(fiber + 0x814);
    for (int i = 0; i < 2; ++i) {
        /* Move directly to the portrait or speaker before pressing the button.
           The caption plate missed, and the old selection is absent or stale. */
        *(unsigned *)(parent + 0x43c) = 0;
        globals[test_layout.selected] = i ? (Value){.type = 2, .value = 5} : (Value){0};
        pressed = i ? 2552 : 2511;
        for (int row = 0; row < 5; ++row) {
            *(unsigned *)(fiber + 0x81c) = test_layout.hits[row];
            Value args[] = {{.type = 2, .value = 2516 + row}, {0}};
            input->type = row != 1;  /* Start with the opposite plate result. */
            ((Syscall)callbacks->hit)(engine, args);
            CHECK(input->type == (row == 1));
        }
        *(unsigned *)(parent + 0x43c) = 4;
        *(unsigned *)(fiber + 0x81c) = test_layout.click;
        ((Syscall)callbacks->input)(engine, NULL);
        CHECK(globals[test_layout.selected].type == 2);
        CHECK(globals[test_layout.selected].value == 2 && input->value == 4);
        frame();
        CHECK(!engine[0xfcb] && !staged);
    }
    pressed = 0;
    /* A click with neither an icon nor a valid row must pass through. */
    globals[test_layout.selected] = (Value){0};
    ((Syscall)callbacks->input)(engine, NULL);
    CHECK(input->value == 4 && globals[test_layout.selected].type == 0);
    globals[test_layout.selected] = (Value){.type = 2, .value = 2};
    *(unsigned *)(fiber + 0x81c) = test_layout.click - 1;
    ((Syscall)callbacks->input)(engine, NULL);
    CHECK(input->value == 4);
    *(unsigned *)(fiber + 0x81c) = test_layout.click;
    ((Syscall)callbacks->input)(engine, NULL);
    CHECK(!input->value && !*(int *)(engine + 0x6a4df4));
    frame();
    CHECK(engine[0xfcb] && *(DWORD *)(engine + SLOT) == 820 && staged);
    read_slot(engine, NULL);
    const Snapshot *snap = (Snapshot *)engine;
    CHECK(!staged && snap->capacity == 8192 && *(int *)snap->data == 39);
    engine[0xfcb] = 0;
    frame();
    CHECK(!memory_prepare_load(40));
    CHECK(memory_prepare_load(39));
    memory_finish_load();
}

int main(int argc, char **argv) {
    char wire[sizeof(test_layout) * 2 + 1];
    RewindLayout decoded;
    for (size_t i = 0; i < sizeof(test_layout); ++i)
        sprintf(wire + 2*i, "%02x", (unsigned)((unsigned char *)&test_layout)[i]);
    CHECK(rewind_decode(wire, &decoded) && !memcmp(&decoded, &test_layout, sizeof(decoded)));
    CHECK(!rewind_decode(wire + 1, &decoded));
    wire[4] = 'g';
    CHECK(!rewind_decode(wire, &decoded));
    wchar_t root[MAX_PATH];
    DWORD len = GetCurrentDirectoryW(MAX_PATH, root);
    CHECK(len && len < MAX_PATH && argc == 2);
    CHECK(GetFileAttributesW(L"test-only.flag") != INVALID_FILE_ATTRIBUTES);
    parent = calloc(1, ENGINE_OFFSET + 0x6a9000);
    CHECK(parent);
    engine = parent + ENGINE_OFFSET;
    CHECK(SetEnvironmentVariableA("FVP_BENCH_PIPE", "wrong-session") && !memory_enabled());
    if (argv[1][0] == 'E') {
        check_registration(root, atoi(argv[1]+1));
        free(parent);
        return 0;
    }
    fiber = engine + 0x68dfc0;
    *(const char **)(engine + PROJECT_PATH) = "profile";
    *(Value **)(engine + 0x68dfbc) = globals;
    *(HistoryRow **)(engine + 0x6a49c8) = rows;
    globals[964] = (Value){.type = 2, .value = 1};
    globals[987] = (Value){.type = 6, .value = 0};
    globals[984] = (Value){.type = 6, .value = 1};
    profile = rewind_profile("HoshiMemo_HD.exe");
    CHECK(profile && !rewind_profile("unknown.exe"));
    logger = report;
    const RewindEngine mock = {mock_input, mock_syscall, mock_syscall, mock_render,
                               mock_capture, lookup, hit_test, &parent};
    RewindLayout bad = test_layout;
    bad.ages = 3067;
    CHECK(!rewind_init(mock, profile, &bad, &host, FALSE));
    CHECK(!rewind_init(rewind_bindings(NULL), profile, &test_layout, &host, FALSE));
    callbacks = rewind_init(mock, profile, &test_layout, &host, FALSE);
    CHECK(callbacks && !rewind_init(mock, profile, &test_layout, &host, FALSE));
    CHECK(steam_start(root, report) && steam_active());
    const char *path = "profile/save/s001.bin";
    if (!strcmp(argv[1], "save")) {
        for (int i = 1; i <= 40; ++i) capture_line(i);
        CHECK(ordinary_history('B', 1, path));
        FILE *save = fopen(path, "wb");
        CHECK(save && fwrite("test", 1, 4, save) == 4);
        CHECK(!fclose(save));
        CHECK(ordinary_history('S', 1, path));
    } else {
        *(int *)(engine + 0x6a49c4) = 39;
        *(unsigned *)(engine + SLOT) = 1;
        engine[0xfcb] = 1;
        frame();
        engine[0xfcb] = 0;
        frame();
    }
    if (!strcmp(argv[1], "fail")) {
        /* A failed archive write must not acknowledge S, and must leave the
           service alive for subsequent requests. Signal the caller so it can
           lock the SQLite archive while this live service remains running. */
        CHECK(ordinary_history('B', 1, path));
        FILE *save = fopen(path, "wb");
        CHECK(save && fwrite("fail", 1, 4, save) == 4);
        CHECK(!fclose(save));
        FILE *ready = fopen("fail.ready", "wb");
        CHECK(ready && fclose(ready) == 0);
        DWORD start = GetTickCount();
        while (GetFileAttributesA("fail.go") == INVALID_FILE_ATTRIBUTES) {
            CHECK(GetTickCount() - start < 10000);
            Sleep(10);
        }
        CHECK(!ordinary_history('S', 1, path));
        CHECK(steam_active());
        errors = 0;  /* ordinary-history-failed is expected here. */
    } else if (!strcmp(argv[1], "unavailable")) {
        CHECK(memory_prepare_load(39));
        memory_finish_load();
        *(const char **)(engine + PROJECT_PATH) = NULL;
        engine[0xfcb] = 1;
        frame();
        engine[0xfcb] = 0;
        frame();
        CHECK(!memory_prepare_load(39));
    } else if (!strcmp(argv[1], "changed")) {
        CHECK(!memory_prepare_load(39));
    } else {
        exercise_history();
    }
    CHECK(!errors);
    steam_cancel();
    CHECK(WaitForSingleObject(child, 5000) == WAIT_OBJECT_0);
    DWORD code;
    CHECK(GetExitCodeProcess(child, &code) && code == 0);
    ((Syscall)callbacks->input)(engine, NULL);
    CHECK(errors == 1 && ((Value *)(fiber + 0x814))->value == 4);
    CloseHandle(cancel);
    CloseHandle(child);
    if (((Snapshot *)engine)->data) HeapFree(GetProcessHeap(), 0, (void *)((Snapshot *)engine)->data);
    free(parent);
    printf("32-bit %s session OK\n", argv[1]);
    return 0;
}
