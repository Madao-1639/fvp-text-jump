#include "plugin.h"
#include "snapshot_memory.h"
#include <bcrypt.h>
#include <stdio.h>

static HANDLE child, cancel;
static PortLog notify;
static BOOL reported;

BOOL steam_active(void) {
    if (child && WaitForSingleObject(child, 0) == WAIT_TIMEOUT) return TRUE;
    if (!reported && notify) {
        reported = TRUE;
        notify(HOSHI_LOG_ERROR, "Snapshot service exited. Rewind disabled for this session.");
    }
    return FALSE;
}

void steam_cancel(void) {
    if (cancel) SetEvent(cancel);
}

/* No launcher environment variables. The child watches the game lifetime
   even if the plugin never receives an unload notification. */
BOOL steam_start(const wchar_t *game, PortLog log) {
    wchar_t dir[MAX_PATH], exe[MAX_PATH], args[2 * MAX_PATH + 128];
    wchar_t ready_name[80], cancel_name[80];
    char pipe[100], session[33];
    BYTE random[16];
    if (child || BCryptGenRandom(NULL, random, sizeof random, BCRYPT_USE_SYSTEM_PREFERRED_RNG) != 0)
        return FALSE;
    for (size_t i = 0; i < sizeof random; ++i)
        snprintf(session + i * 2, 3, "%02x", (unsigned)random[i]);
    snprintf(pipe, sizeof pipe, "\\\\.\\pipe\\FvpSteam-%s", session);
    swprintf(ready_name, ARRAYSIZE(ready_name), L"Local\\FvpReady-%hs", session);
    swprintf(cancel_name, ARRAYSIZE(cancel_name), L"Local\\FvpCancel-%hs", session);
    if (wcslen(game) + 60 >= MAX_PATH) return FALSE;
    swprintf(dir, ARRAYSIZE(dir), L"%ls\\plugin\\FVP-Text-Jump", game);
    swprintf(exe, ARRAYSIZE(exe), L"%ls\\python.exe", dir);
    swprintf(args, ARRAYSIZE(args), L"\"%ls\" -I -B service.py %hs %lu", exe, session,
             (unsigned long)GetCurrentProcessId());

    HANDLE ready = CreateEventW(NULL, TRUE, FALSE, ready_name);
    cancel = CreateEventW(NULL, TRUE, FALSE, cancel_name);
    BOOL ok = FALSE;
    PROCESS_INFORMATION pi = {0};
    STARTUPINFOW si = {0};
    si.cb = sizeof si;
    if (ready && cancel && CreateProcessW(exe, args, NULL, NULL, FALSE,
            CREATE_NO_WINDOW, NULL, dir, &si, &pi)) {
        CloseHandle(pi.hThread);
        child = pi.hProcess;
        notify = log;
        HANDLE wait[] = {ready, child};
        ok = WaitForMultipleObjects(2, wait, FALSE, 4000) == WAIT_OBJECT_0 &&
             steam_active() && memory_connect(pipe, child);
    }
    if (ready) CloseHandle(ready);
    if (!ok) {
        steam_cancel();
        if (cancel) CloseHandle(cancel);
        if (child) CloseHandle(child);
        child = cancel = NULL;
    }
    return ok;
}
