#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <wchar.h>

// Launch the same local service as _StartGameZH.bat, without a shell.
int WINAPI WinMain(HINSTANCE instance, HINSTANCE previous, LPSTR args, int show) {
    wchar_t root[MAX_PATH], python[MAX_PATH];
    DWORD size = GetModuleFileNameW(NULL, root, MAX_PATH);
    if (!size || size >= MAX_PATH) return 1;
    wchar_t *end = wcsrchr(root, L'\\');
    if (!end) return 1;
    *end = 0;
    int n = swprintf(python, MAX_PATH, L"%ls\\.fvp-text-jump\\app\\runtime\\python.exe", root);
    wchar_t command[] = L"python.exe .fvp-text-jump\\app\\player.pyc launch .";
    STARTUPINFOW si = {sizeof(si)};
    PROCESS_INFORMATION pi = {0};
    if (n < 0 || n >= MAX_PATH ||
        !CreateProcessW(python, command, NULL, NULL, FALSE, CREATE_NEW_CONSOLE,
                        NULL, root, &si, &pi)) {
        MessageBoxW(NULL, L"Cannot start FVP Text Jump. Check the installation.", L"FVP", MB_ICONERROR);
        return 1;
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return 0;
}
