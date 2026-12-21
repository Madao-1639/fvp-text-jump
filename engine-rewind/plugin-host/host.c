/* One x86 host for the seven verified original releases. The original
   adapter's existing import set is sufficient. No loading from DllMain. */
#define WIN32_LEAN_AND_MEAN
#define FVP_BUILD_HOST
#include <windows.h>
#include <bcrypt.h>
#include <shlobj.h>
#include <stdio.h>
#include <string.h>
#include <wchar.h>
#include "fvp_plugin.h"
#include "files.h"
#include "games.h"

enum { MAX_PLUGINS = 16, MAX_ID = 32 };
static INIT_ONCE started = INIT_ONCE_STATIC_INIT;
static HANDLE session = INVALID_HANDLE_VALUE;
static wchar_t root[MAX_PATH];
static char plan[MAX_PLUGINS * (MAX_ID + 66) + 1];
static FvpHost hosts[MAX_PLUGINS];
static FvpFiles provider;
static const FvpFiles normal = {CreateFileA, CloseHandle, FindFirstFileA, DeleteFileA,
                                CopyFileA, ReadFile, GetFileSize, SetFilePointer};
static const FvpFiles *io = &normal;

static void __cdecl report(const char *id, const char *event) {
    char line[192];
    DWORD n;
    int len = snprintf(line, sizeof line, "%s %s", id, event);
    if (len > 0 && len < (int)sizeof line) WriteFile(session, line, len, &n, NULL);
}

static BOOL trusted_file(HANDLE file, const char *expected) {
    BY_HANDLE_FILE_INFORMATION attrs;
    if (!GetFileInformationByHandle(file, &attrs) || attrs.nNumberOfLinks != 1 ||
        attrs.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT ||
        attrs.nFileSizeHigh || !attrs.nFileSizeLow || attrs.nFileSizeLow > (32u << 20)) return FALSE;
    BCRYPT_ALG_HANDLE alg = NULL;
    BCRYPT_HASH_HANDLE hash = NULL;
    BYTE buf[16384], digest[32];
    DWORD left = attrs.nFileSizeLow, n;
    BOOL ok = !BCryptOpenAlgorithmProvider(&alg, BCRYPT_SHA256_ALGORITHM, NULL, 0) &&
              !BCryptCreateHash(alg, &hash, NULL, 0, NULL, 0, 0);
    while (ok && left) {
        ok = ReadFile(file, buf, sizeof buf, &n, NULL) && n && n <= left &&
             !BCryptHashData(hash, buf, n, 0);
        if (ok) left -= n;
    }
    if (ok) ok = !BCryptFinishHash(hash, digest, sizeof digest, 0);
    if (hash) BCryptDestroyHash(hash);
    if (alg) BCryptCloseAlgorithmProvider(alg, 0);
    if (!ok) return FALSE;
    char hex[65];
    for (unsigned i = 0; i < 32; ++i) snprintf(hex+2*i, 3, "%02x", (unsigned)digest[i]);
    return !strcmp(hex, expected);
}

static void load_one(FvpHost *api, const char *sha) {
    const char *id = api->plugin_id;
    wchar_t file[MAX_PATH];
    int len = swprintf(file, MAX_PATH, L"%ls\\.fvp-host\\plugins\\%hs.plugin.dll", root, id);
    if (len < 0 || len >= MAX_PATH) { report(id, "E11-path"); return; }
    HANDLE fd = CreateFileW(file, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING,
                            FILE_FLAG_OPEN_REPARSE_POINT, NULL);
    if (fd == INVALID_HANDLE_VALUE) { report(id, "E12-missing"); return; }
    if (!trusted_file(fd, sha)) {
        CloseHandle(fd);
        report(id, "E13-digest");
        return;
    }
    HMODULE module = LoadLibraryExW(file, NULL, LOAD_LIBRARY_SEARCH_SYSTEM32);
    CloseHandle(fd);
    if (!module) { report(id, "E14-library"); return; }
    FvpInit init = (FvpInit)GetProcAddress(module, "FvpPlugin_Init");
    if (!init) {
        FreeLibrary(module);
        report(id, "E15-export");
        return;
    }
    BOOL jump = !strcmp(id, "Text-Jump");
    if (jump) api->reserved = &provider;
    int code = init(api);
    if (code != 0) {
        char error[48];
        snprintf(error, sizeof error, "E16-init-%d", code);
        report(id, error);
        return;
    }
    if (jump) {
        if (!provider.open || !provider.close || !provider.find || !provider.remove ||
            !provider.copy || !provider.read || !provider.size || !provider.seek) {
            report(id, "E17-io");
            return;
        }
        io = &provider;
    }
    report(id, "ready");
}

static BOOL CALLBACK startup(PINIT_ONCE once, PVOID param, PVOID *ctx) {
    (void)once; (void)param; (void)ctx;
    wchar_t path[MAX_PATH], token[34];
    DWORD n = GetEnvironmentVariableW(L"FVP_HOST_SESSION", token, ARRAYSIZE(token));
    if (n != 32 || wcsspn(token, L"0123456789abcdef") != 32) return TRUE;
    n = GetModuleFileNameW(NULL, path, MAX_PATH);
    if (!n || n >= MAX_PATH) return TRUE;
    wchar_t *exe = wcsrchr(path, L'\\');
    if (!exe) return TRUE;
    *exe++ = 0;
    n = GetEnvironmentVariableW(L"FVP_BENCH_ROOT", root, MAX_PATH);
    if (!n || n >= MAX_PATH || _wcsicmp(root, path)) return TRUE;
    unsigned g = 0;
    while (g < ARRAYSIZE(games) && _wcsicmp(exe, games[g].filename)) ++g;
    if (g == ARRAYSIZE(games)) return TRUE;
    swprintf(path, MAX_PATH, L"\\\\.\\pipe\\fvp-host-%ls", token);
    /* A non-inheritable connection doubles as a lifetime signal. Windows closes
       it on game exit even if the CHS launcher returned before the game. */
    session = CreateFileW(path, GENERIC_READ | GENERIC_WRITE, 0, NULL, OPEN_EXISTING, 0, NULL);
    if (session == INVALID_HANDLE_VALUE) return TRUE;
    report(games[g].id, "connected");
    n = GetEnvironmentVariableA("FVP_HOST_PLUGINS", plan, sizeof plan);
    if (n >= sizeof plan) { report("host", "E10-plan"); return TRUE; }
    unsigned count = 0;
    char *line = plan;
    while (*line) {
        char *next = strchr(line, ';');
        if (next) *next++ = 0;
        char *hash = strchr(line, ':');
        if (!hash || count == MAX_PLUGINS) goto invalid;
        *hash++ = 0;
        size_t length = strlen(line);
        if (!length || length > MAX_ID ||
            strspn(line, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_") != length ||
            strlen(hash) != 64 || strspn(hash, "0123456789abcdef") != 64) goto invalid;
        for (unsigned i = 0; i < count; ++i)
            if (!_stricmp(hosts[i].plugin_id, line)) goto invalid;
        hosts[count++] = (FvpHost){FVP_PLUGIN_ABI, sizeof(FvpHost), games[g].id,
                                   games[g].exe, line, root, report, NULL};
        if (!next) break;
        line = next;
    }
    for (unsigned i = 0; i < count; ++i) {
        const char *id = hosts[i].plugin_id;
        load_one(&hosts[i], id + strlen(id) + 1);
    }
    report("host", "ready");
    return TRUE;
invalid:
    report("host", "E10-plan");
    return TRUE;
}

/* Called by the executable's CRT on the main thread before WinMain. */
void WINAPI fvp_start(LPSTARTUPINFOA info) {
    GetStartupInfoA(info);
    DWORD status = GetLastError();
    InitOnceExecuteOnce(&started, startup, NULL, NULL);
    SetLastError(status);
}

HRESULT WINAPI rw_folder(HWND hwnd, int csidl, HANDLE token, DWORD flags, LPSTR result) {
    if (session == INVALID_HANDLE_VALUE)
        return SHGetFolderPathA(hwnd, csidl, token, flags, result);
    char dir[MAX_PATH];
    DWORD n = GetEnvironmentVariableA("FVP_BENCH_ROOT", dir, MAX_PATH);
    if (!n || n >= MAX_PATH - 40) return E_ACCESSDENIED;
    /* Switching individual plugins must never change the save directory. */
    snprintf(result, MAX_PATH, "%s\\.rwbench\\chunks", dir);
    return S_OK;
}

HANDLE WINAPI rw_open(LPCSTR p,DWORD a,DWORD s,LPSECURITY_ATTRIBUTES d,DWORD c,DWORD f,HANDLE t) {
    return io->open(p,a,s,d,c,f,t);
}
BOOL WINAPI rw_close(HANDLE h) { return io->close(h); }
HANDLE WINAPI rw_find(LPCSTR p, LPWIN32_FIND_DATAA d) { return io->find(p,d); }
BOOL WINAPI rw_delete(LPCSTR p) { return io->remove(p); }
BOOL WINAPI rw_copy(LPCSTR a,LPCSTR b,BOOL f) { return io->copy(a,b,f); }
BOOL WINAPI rw_read(HANDLE h,void *p,DWORD n,DWORD *r,OVERLAPPED *v) { return io->read(h,p,n,r,v); }
DWORD WINAPI rw_size(HANDLE h,DWORD *hi) { return io->size(h,hi); }
DWORD WINAPI rw_seek(HANDLE h,LONG n,LONG *hi,DWORD mode) { return io->seek(h,n,hi,mode); }
