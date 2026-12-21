/* HoshiMemo CN HD Port v0.2.0-beta.2, Chinese base script only. */
#include "plugin.h"
#include <bcrypt.h>
#include <stdio.h>
#include <string.h>
#include <wchar.h>

static const char engine_sha[] = "81a156e0a76b140b7f1aa4d97e363882a3c1bd5699d297c9e21c807104a687bb";
static const char script_sha[] = "6c9d8c50f2fa59dbfe9180528aa9e21bccac163979b99f7f5a8e86f1870fb98e";
static const char old_jump_sha[] = "83a7aa84503e07148f0a445c76f88d9b3243332b1e99a9f17bbac4c0e30f9b56";

#include "runtime_manifest.h"

static struct {
    wchar_t game[MAX_PATH], exe[MAX_PATH];
    uintptr_t base;
    PortLog log;
    LONG state;
} port;

static BOOL resolve(const char *utf8, wchar_t *full) {
    wchar_t native[MAX_PATH];
    if (!utf8 || !*utf8 ||
        !MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, utf8, -1, native, MAX_PATH))
        return FALSE;
    DWORD len = GetFullPathNameW(native, MAX_PATH, full, NULL);
    if (!len || len >= MAX_PATH) return FALSE;
    if (len > 3 && full[len-1] == L'\\') full[len-1] = 0;
    return TRUE;
}

static BOOL file_matches(const wchar_t *path, DWORD length, const char *expected) {
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE,
                              NULL, OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, NULL);
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    BCRYPT_ALG_HANDLE alg = NULL;
    BCRYPT_HASH_HANDLE hash = NULL;
    LARGE_INTEGER size;
    BYTE buf[16384], digest[32];
    DWORD n;
    BOOL ok = GetFileSizeEx(file, &size) && size.QuadPart == length &&
        !BCryptOpenAlgorithmProvider(&alg, BCRYPT_SHA256_ALGORITHM, NULL, 0) &&
        !BCryptCreateHash(alg, &hash, NULL, 0, NULL, 0, 0);
    while (ok && length) {
        ok = ReadFile(file, buf, sizeof buf, &n, NULL) && n && n <= length &&
             !BCryptHashData(hash, buf, n, 0);
        if (ok) length -= n;
    }
    if (ok) ok = !BCryptFinishHash(hash, digest, sizeof digest, 0);
    if (hash) BCryptDestroyHash(hash);
    if (alg) BCryptCloseAlgorithmProvider(alg, 0);
    CloseHandle(file);
    if (!ok) return FALSE;
    char hex[65];
    for (unsigned i = 0; i < 32; ++i) snprintf(hex + 2*i, 3, "%02x", (unsigned)digest[i]);
    return !strcmp(hex, expected);
}

static int reject(int code, const char *message) {
    port.log(HOSHI_LOG_ERROR, message);
    return code;
}

__declspec(dllexport) int __cdecl HoshiPlugin_Init(const HoshiHostApi *api) {
    if (!api || api->abi_version != HOSHI_PLUGIN_ABI || api->struct_size < sizeof *api || !api->log) return 1;
    if (InterlockedCompareExchange(&port.state, 1, 0) != 0) return 2;
    port.log = api->log;
    wchar_t script[MAX_PATH], path[MAX_PATH];
    if (!resolve(api->game_dir, port.game) || !resolve(api->exe_path, port.exe) ||
        !resolve(api->scn_path, script) || wcslen(port.game) + 90 >= MAX_PATH)
        return reject(3, "E03 Invalid host paths. Use CN HD Port v0.2.0-beta.2.");
    swprintf(path, MAX_PATH, L"%ls\\HoshiMemo_HD.exe", port.game);
    if (_wcsicmp(path, port.exe) || !file_matches(port.exe, 625664, engine_sha))
        return reject(4, "E04 Unsupported original HoshiMemo_HD.exe. Rewind disabled.");
    swprintf(path, MAX_PATH, L"%ls\\scn.hcb", port.game);
    if (_wcsicmp(path, script))
        return reject(5, "E05 Expected scn.hcb in the game folder. Check the host version.");
    if (!file_matches(script, 4787586, script_sha)) {
        if (file_matches(script, 4788907, old_jump_sha))
            return reject(6, "E06 Legacy script rewind detected. Restore the base scn.hcb first.");
        return reject(7, "E07 Unsupported scn.hcb. Use the unmodified beta.2 Chinese script.");
    }
    for (size_t i = 0; i < ARRAYSIZE(runtime_files); ++i) {
        swprintf(path, MAX_PATH, L"%ls\\plugin\\FVP-Text-Jump\\%ls", port.game,
                 runtime_files[i].name);
        if (!file_matches(path, runtime_files[i].size, runtime_files[i].sha)) {
            char reason[180];
            snprintf(reason, sizeof reason, "E08 Missing or changed runtime file: %ls. Extract the full plugin ZIP.",
                     runtime_files[i].name);
            return reject(8, reason);
        }
    }
    port.base = api->exe_base;
    port.log(HOSHI_LOG_INFO, "FVP Text Jump " PLUGIN_VERSION ": verified Steam HD, scn.hcb and runtime.");
    InterlockedExchange(&port.state, 2);
    return 0;
}

__declspec(dllexport) void __cdecl HoshiPlugin_PostInit(void) {
    if (InterlockedCompareExchange(&port.state, 3, 2) != 2) return;
    wchar_t exe[MAX_PATH];
    DWORD n = GetModuleFileNameW(NULL, exe, MAX_PATH);
    if (!n || n >= MAX_PATH || _wcsicmp(exe, port.exe) ||
        (uintptr_t)GetModuleHandleW(NULL) != port.base || port.base != 0x400000) {
        reject(9, "E09 The loaded game does not match the verified Steam HD engine.");
        return;
    }
    if (steam_attach((unsigned char *)port.base, port.game, port.log))
        port.log(HOSHI_LOG_INFO, "Ready: Chinese backlog, F7 and local save history.");
}
