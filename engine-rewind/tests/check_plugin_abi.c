/* Exercise the packaged x86 DLL from a 32-bit test process, without a game. */
#include <windows.h>
#include <shellapi.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef void (*LogFn)(int, const char *);
typedef struct {
    uint32_t version;
    uint32_t size;
    const char *game;
    const char *exe;
    const char *script;
    uintptr_t base;
    LogFn log;
} Api;
typedef int (__cdecl *InitFn)(const Api *);
typedef void (__cdecl *PostFn)(void);

static char last_log[512];

static void __cdecl record_log(int level, const char *message) {
    (void)level;
    if (message) {
        lstrcpynA(last_log, message, sizeof last_log);
    }
}

static BOOL wide_to_utf8(const wchar_t *wide, char *out, int capacity) {
    int n = WideCharToMultiByte(CP_UTF8, 0, wide, -1, out, capacity, NULL, NULL);
    return n > 0 && n <= capacity;
}

int main(void) {
    int argc = 0;
    wchar_t **argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!argv || argc != 3) {
        fprintf(stderr, "usage: check_plugin_abi <game-dir> <expected-code>\n");
        return 2;
    }
    wchar_t dll_path[MAX_PATH], game_w[MAX_PATH];
    if (!GetFullPathNameW(argv[1], MAX_PATH, game_w, NULL)) return 2;
    int expected = _wtoi(argv[2]);
    LocalFree(argv);

    enum { INPUT_CHARS = 1024, PATH_CHARS = 2048 };
    char game[INPUT_CHARS], wrong[PATH_CHARS];
    if (!wide_to_utf8(game_w, game, sizeof game)) return 2;
    swprintf(dll_path, MAX_PATH, L"%ls\\plugin\\FVP-Text-Jump.plugin.dll", game_w);
    snprintf(wrong, sizeof wrong, "%s\\wrong-name.hcb", game);

    HMODULE module = LoadLibraryExW(dll_path, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (!module) {
        fprintf(stderr, "LoadLibraryExW failed err=%lu\n", (unsigned long)GetLastError());
        return 1;
    }
    InitFn init = (InitFn)GetProcAddress(module, "HoshiPlugin_Init");
    PostFn post = (PostFn)GetProcAddress(module, "HoshiPlugin_PostInit");
    if (!init || !post) {
        fprintf(stderr, "missing plugin exports\n");
        return 1;
    }

    char api_game[PATH_CHARS], api_exe[PATH_CHARS], api_script[PATH_CHARS];
    snprintf(api_game, sizeof api_game, "%s", game);
    snprintf(api_exe, sizeof api_exe, "%s\\HoshiMemo_HD.exe", game);
    snprintf(api_script, sizeof api_script, "%s\\scn.hcb", game);
    Api api = {1, (uint32_t)sizeof(Api), api_game, api_exe, api_script, 0x400000, record_log};

    post();
    if (last_log[0] || init(NULL) != 1) {
        fprintf(stderr, "pre-init guard failed\n");
        return 1;
    }
    api.version = 2;
    if (init(&api) != 1) {
        fprintf(stderr, "abi version guard failed\n");
        return 1;
    }
    api.version = 1;
    api.size = 16;
    if (init(&api) != 1) {
        fprintf(stderr, "api size guard failed\n");
        return 1;
    }
    api.size = (uint32_t)sizeof(Api);
    if (expected == 3) api.game = "";
    if (expected == 5) api.script = wrong;

    last_log[0] = 0;
    int result = init(&api);
    if (result != expected) {
        fprintf(stderr, "Init result %d, expected %d, log=%s\n", result, expected, last_log);
        return 1;
    }
    if (init(&api) != 2) {
        fprintf(stderr, "repeat Init guard failed\n");
        return 1;
    }
    post();
    char prefix[16];
    snprintf(prefix, sizeof prefix, "E%02d ", expected ? expected : 9);
    if (strncmp(last_log, prefix, strlen(prefix)) != 0) {
        fprintf(stderr, "unexpected log %s, expected prefix %s\n", last_log, prefix);
        return 1;
    }
    char previous[512];
    lstrcpynA(previous, last_log, sizeof previous);
    post();
    if (strcmp(previous, last_log) != 0) {
        fprintf(stderr, "repeat PostInit logged again\n");
        return 1;
    }
    return 0;
}
