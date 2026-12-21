#include "fvp_plugin.h"
#include <string.h>

/* Only recover a completely unreachable, regular top-level window. Keep its
   size, focus, z-order and the user's partially visible placement intact. */
static BOOL CALLBACK recover(HWND window, LPARAM param) {
    DWORD pid = 0;
    RECT rect;
    GetWindowThreadProcessId(window, &pid);
    if (pid != GetCurrentProcessId() || !IsWindowVisible(window) || IsIconic(window) ||
        IsZoomed(window) || GetWindow(window, GW_OWNER) ||
        (GetWindowLongW(window, GWL_STYLE) & WS_CAPTION) != WS_CAPTION ||
        (GetWindowLongW(window, GWL_EXSTYLE) & WS_EX_TOOLWINDOW) ||
        !GetWindowRect(window, &rect) || IsRectEmpty(&rect) ||
        MonitorFromRect(&rect, MONITOR_DEFAULTTONULL)) return TRUE;
    MONITORINFO monitor = { .cbSize = sizeof monitor };
    if (GetMonitorInfoW(MonitorFromRect(&rect, MONITOR_DEFAULTTONEAREST), &monitor)) {
        if (SetWindowPos(window, NULL, monitor.rcWork.left, monitor.rcWork.top, 0, 0,
                         SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)) {
            *(BOOL *)param = TRUE;
            return FALSE;
        }
    }
    return TRUE;
}

static void CALLBACK tick(HWND window, UINT message, UINT_PTR timer, DWORD time) {
    (void)window; (void)message; (void)time;
    static unsigned attempts;
    BOOL moved = FALSE;
    EnumThreadWindows(GetCurrentThreadId(), recover, (LPARAM)&moved);
    if (moved || ++attempts >= 60) KillTimer(NULL, timer);
}

int __cdecl FvpPlugin_Init(const FvpHost *host) {
    if (!host || host->abi_version != FVP_PLUGIN_ABI || host->struct_size < sizeof *host ||
        strcmp(host->plugin_id, "WindowFix")) return 1;
    return SetTimer(NULL, 0, 500, tick) ? 0 : 2;
}
