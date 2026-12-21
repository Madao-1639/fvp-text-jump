/* Test only. Last plugin in an isolated startup probe, before WinMain.
   It is never packaged. No game assets, input, save contents or UI are needed. */
#include "fvp_plugin.h"
#include <stdio.h>
#include <string.h>

int __cdecl FvpPlugin_Init(const FvpHost *api) {
    if (!api || api->abi_version != FVP_PLUGIN_ABI || api->struct_size < sizeof *api ||
        api->reserved || strcmp(api->plugin_id, "ZProbe") ||
        GetFileAttributesW(L".fvp-test-only") == INVALID_FILE_ATTRIBUTES) return 1;
    HMODULE host = GetModuleHandleW(L"RWBench.dll");
    typedef HRESULT (WINAPI *Folder)(HWND,int,HANDLE,DWORD,LPSTR);
    typedef HANDLE (WINAPI *Open)(LPCSTR,DWORD,DWORD,LPSECURITY_ATTRIBUTES,DWORD,DWORD,HANDLE);
    typedef BOOL (WINAPI *Read)(HANDLE,LPVOID,DWORD,LPDWORD,LPOVERLAPPED);
    typedef BOOL (WINAPI *Close)(HANDLE);
    Folder folder = (Folder)GetProcAddress(host, "rw_folder");
    Open open = (Open)(void *)GetProcAddress(host, "rw_open");
    Read read = (Read)GetProcAddress(host, "rw_read");
    Close close = (Close)GetProcAddress(host, "rw_close");
    char path[MAX_PATH], base[MAX_PATH], expected[MAX_PATH], sentinel[4];
    DWORD n;
    if (folder && open && read && close && GetEnvironmentVariableA("FVP_BENCH_ROOT", base, MAX_PATH) &&
        snprintf(expected, MAX_PATH, "%s\\.rwbench\\chunks", base) > 0 &&
        folder(NULL, 5, NULL, 0, path) == S_OK && !_stricmp(path, expected)) {
        api->log("ZProbe", "save-path-ok");
        HANDLE f = open(".fvp-test-only", GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
        if (f != INVALID_HANDLE_VALUE && read(f, sentinel, 4, &n, NULL) && n == 4 &&
            !memcmp(sentinel, "TEST", 4) && close(f)) api->log("ZProbe", "io-ok");
    }
    api->log("ZProbe", IsProcessDPIAware() ? "dpi-aware" : "dpi-default");
    api->log("ZProbe", "startup-end");
    ExitProcess(0);
}
