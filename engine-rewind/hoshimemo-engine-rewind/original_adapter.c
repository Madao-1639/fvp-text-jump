#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "snapshot_memory.h"
#include "rewind_core.h"

#ifndef FVP_RW_ENGINE_EXE
#define FVP_RW_ENGINE_EXE "Hoshimemo_HD.exe"
#endif

enum { FIRST_SLOT = FVP_RW_NATIVE_FIRST, PROJECT_PATH = 0x6a7e64 };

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
static BOOL snapshot_path(char path[MAX_PATH], unsigned index) {
    unsigned char *owner = *(unsigned char **)(image + 0x81368);
    if (!owner) return FALSE;
    const char *directory = *(const char **)(owner + PROJECT_PATH);
    if (!directory) return FALSE;
    int count = snprintf(path, MAX_PATH, "%s/save/s%03u.bin", directory, FIRST_SLOT + index);
    return count > 0 && count < MAX_PATH;
}

static BOOL point_available(unsigned index) {
    char path[MAX_PATH];
    WIN32_FIND_DATAA entry;
    if (!snapshot_path(path, index)) return FALSE;
    HANDLE found = rw_find(path, &entry);
    if (found == INVALID_HANDLE_VALUE) return FALSE;
    FindClose(found);
    return entry.nFileSizeLow > 0 && entry.nFileSizeHigh == 0;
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

static void disk_discard(unsigned index) {
    char path[MAX_PATH];
    if (snapshot_path(path, index)) rw_delete(path);
}

static void log_event(const char *event, unsigned sequence, unsigned value) {
    FILE *log = fopen(".rwbench\\engine.log", "a");
    if (!log) return;
    fprintf(log, "%s %u %u\n", event, sequence, value);
    fclose(log);
}

static const RewindDisk full_mode = {point_available, capture_snapshot, disk_discard};
static const RewindHost original_host = {.disk = &full_mode, .log = log_event};

static BOOL install_hooks(const RewindCallbacks *callbacks) {
    const Patch patches[] = {
        {0x3fd7f, 0x437750, callbacks->input, FUNCTION_POINTER},
        {0x403f6, 0x43b9c0, callbacks->hit, FUNCTION_POINTER},
        {0x3fca3, 0x43a5e0, callbacks->history, FUNCTION_POINTER},
        {0x3f796, 0x438d20, callbacks->render, RELATIVE_CALL},
        {0x3f7d3, 0x43de90, callbacks->capture, RELATIVE_CALL},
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

static BOOL activate(const char *exe) {
    char root[MAX_PATH], executable[MAX_PATH], expected[MAX_PATH];
    DWORD size = GetEnvironmentVariableA("FVP_BENCH_ROOT", root, MAX_PATH);
    if (!size || size >= MAX_PATH || size + strlen(exe) + 2 > MAX_PATH) return FALSE;
    snprintf(expected, MAX_PATH, "%s\\%s", root, exe);
    size = GetModuleFileNameA(NULL, executable, MAX_PATH);
    if (!size || size >= MAX_PATH || _stricmp(executable, expected)) return FALSE;
    char flag[4];
    BOOL trace = GetEnvironmentVariableA("FVP_ENGINE_TRACE", flag, sizeof flag) == 1 && flag[0] == '1';
    image = (unsigned char *)GetModuleHandleW(NULL);
    char wire[sizeof(RewindLayout) * 2 + 1];
    RewindLayout layout;
    if (GetEnvironmentVariableA("FVP_REWIND_LAYOUT", wire, sizeof wire) != sizeof wire-1 ||
        !rewind_decode(wire, &layout)) return FALSE;
    const RewindCallbacks *callbacks = rewind_init(rewind_bindings(image), rewind_profile(exe),
                                                   &layout, &original_host, trace);
    return callbacks && install_hooks(callbacks);
}

#ifdef FVP_SEVEN_PLUGIN
#include "fvp_plugin.h"
#include "files.h"
const char *fvp_engine_exe;
BOOL WINAPI rw_copy(LPCSTR,LPCSTR,BOOL);
BOOL WINAPI rw_read(HANDLE,void *,DWORD,DWORD *,OVERLAPPED *);
DWORD WINAPI rw_size(HANDLE,DWORD *);
DWORD WINAPI rw_seek(HANDLE,LONG,LONG *,DWORD);

int __cdecl FvpPlugin_Init(const FvpHost *api) {
    if (!api || api->abi_version != FVP_PLUGIN_ABI || api->struct_size < sizeof *api ||
        !api->reserved || strcmp(api->plugin_id, "Text-Jump") ||
        !rewind_profile(api->engine_exe) || fvp_engine_exe) return 1;
    if (!GetEnvironmentVariableA("FVP_BENCH_PIPE", NULL, 0)) return 2;
    fvp_engine_exe = api->engine_exe;
    if (!activate(fvp_engine_exe)) return 3;
    *(FvpFiles *)api->reserved = (FvpFiles){rw_open, rw_close, rw_find, rw_delete,
                                           rw_copy, rw_read, rw_size, rw_seek};
    return 0;
}
#else
BOOL WINAPI DllMain(HINSTANCE library, DWORD reason, LPVOID reserved) {
    (void)library;
    (void)reserved;
    return reason != DLL_PROCESS_ATTACH || activate(FVP_RW_ENGINE_EXE);
}
#endif
