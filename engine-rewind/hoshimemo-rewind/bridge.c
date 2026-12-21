#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0601
#endif
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shlobj.h>
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef FVP_RW_NATIVE_FIRST
#define FVP_RW_NATIVE_FIRST 600
#endif
#ifdef FVP_SEVEN_PLUGIN
extern const char *fvp_engine_exe;
#define FVP_RW_ENGINE_EXE fvp_engine_exe
#elif !defined(FVP_RW_ENGINE_EXE)
#define FVP_RW_ENGINE_EXE "Hoshimemo_HD.exe"
#endif
#define FVP_RW_STORE_FIRST 600
#define FVP_RW_SLOTS 64

#ifdef FVP_RW_MEMORY
#include "snapshot_memory.h"
#endif

typedef struct {
    HANDLE handle;
    unsigned slot;
    BOOL writing;
    char temporary[MAX_PATH];
} Pending;

static SRWLOCK pending_lock = SRWLOCK_INIT;
static Pending pending[32];

static BOOL lab_root(char *root) {
    char image[MAX_PATH];
    DWORD length = GetEnvironmentVariableA("FVP_BENCH_ROOT", root, MAX_PATH);
    if (!length || length >= MAX_PATH - 40 || !GetModuleFileNameA(NULL, image, MAX_PATH)) return FALSE;
    char *suffix = strrchr(image, '\\');
    if (!suffix || _stricmp(suffix + 1, FVP_RW_ENGINE_EXE)) return FALSE;
    *suffix = 0;
    return !_stricmp(image, root);
}

static BOOL inside_lab(const char *path, const char *root, char *absolute) {
    DWORD span = GetFullPathNameA(path, MAX_PATH, absolute, NULL);
    size_t prefix = strlen(root);
    return span && span < MAX_PATH && !_strnicmp(root, absolute, prefix) && absolute[prefix] == '\\';
}

static unsigned rewind_slot(const char *path, char *root) {
    char absolute[MAX_PATH], pipe[MAX_PATH];
    if (!path || !GetEnvironmentVariableA("FVP_BENCH_PIPE", pipe, MAX_PATH) || !lab_root(root)) return 0;
    if (!inside_lab(path, root, absolute)) return 0;
    char *base = strrchr(absolute, '\\');
    if (!base || base < absolute + 5 || _strnicmp(base - 5, "\\save\\", 6)) return 0;
    if (strlen(++base) != 8 || tolower((unsigned char)base[0]) != 's' || _stricmp(base + 4, ".bin")) return 0;
    for (unsigned i = 1; i < 4; ++i) {
        if (base[i] < '0' || base[i] > '9') return 0;
    }
    unsigned slot = (base[1] - '0') * 100 + (base[2] - '0') * 10 + base[3] - '0';
#ifdef FVP_RW_MEMORY
    // Only a prepared rewind read owns 820. FHD uses this range for native saves.
    if (slot != FVP_RW_NATIVE_FIRST || !memory_size(0)) return 0;
#endif
    if (slot < FVP_RW_NATIVE_FIRST || slot >= FVP_RW_NATIVE_FIRST + FVP_RW_SLOTS) return 0;
    return slot - FVP_RW_NATIVE_FIRST + FVP_RW_STORE_FIRST;
}

#ifdef FVP_RW_MEMORY
BOOL ordinary_history(char, unsigned, const char *);
static int ordinary_slot(const char *path) {
    char root[MAX_PATH], absolute[MAX_PATH];
    if (!path || !lab_root(root) || !inside_lab(path, root, absolute)) return -1;
    char *name = strrchr(absolute, '\\');
    if (!name || name < absolute + 5 || _strnicmp(name-5, "\\save", 5)) return -1;
    ++name;
    if (strlen(name) != 8 || tolower((unsigned char)*name) != 's' ||
        strspn(name+1, "0123456789") != 3 || _stricmp(name+4, ".bin")) return -1;
    int slot = atoi(name+1);
    return slot < 800 ? slot : -1;
}
#endif

static BOOL exchange(char command, unsigned slot, const char *temp, DWORD *size) {
    char pipe[MAX_PATH], request[80], reply[48];
    DWORD written, received;
    if (!GetEnvironmentVariableA("FVP_BENCH_PIPE", pipe, MAX_PATH)) return FALSE;
    HANDLE io = CreateFileA(pipe, GENERIC_READ | GENERIC_WRITE, 0, NULL, OPEN_EXISTING, 0, NULL);
    if (io == INVALID_HANDLE_VALUE && GetLastError() == ERROR_PIPE_BUSY && WaitNamedPipeA(pipe, 3000)) {
        io = CreateFileA(pipe, GENERIC_READ | GENERIC_WRITE, 0, NULL, OPEN_EXISTING, 0, NULL);
    }
    if (io == INVALID_HANDLE_VALUE) return FALSE;
    DWORD mode = PIPE_READMODE_MESSAGE;
    const char *base = temp ? strrchr(temp, '\\') + 1 : "-";
    int length = snprintf(request, sizeof(request), "%c %u %s", command, slot, base);
    BOOL ok = length > 0 && length < (int)sizeof(request) && SetNamedPipeHandleState(io, &mode, NULL, NULL)
           && WriteFile(io, request, length, &written, NULL) && written == (DWORD)length
           && ReadFile(io, reply, sizeof(reply) - 1, &received, NULL) && received && reply[0] == 'Y';
    if (ok && size) {
        reply[received] = 0;
        *size = strtoul(reply + 1, NULL, 10);
    }
    CloseHandle(io);
    return ok;
}

static BOOL temp_file(const char *root, char *target) {
    char dir[MAX_PATH];
    snprintf(dir, sizeof(dir), "%s\\.rwbench", root);
    return GetTempFileNameA(dir, "rwb", 0, target) != 0;
}

#ifndef FVP_SEVEN_PLUGIN
__declspec(dllexport) HRESULT WINAPI rw_folder(HWND hwnd, int csidl, HANDLE token, DWORD flags, LPSTR result) {
    char root[MAX_PATH], pipe[128];
    if (!lab_root(root)) return E_ACCESSDENIED;
    const char *mode = GetEnvironmentVariableA("FVP_BENCH_PIPE", pipe, sizeof(pipe)) ? "chunks" : "full";
    snprintf(result, MAX_PATH, "%s\\.rwbench\\%s", root, mode);
    return S_OK;
}
#endif

__declspec(dllexport) HANDLE WINAPI rw_open(LPCSTR path, DWORD access, DWORD share,
        LPSECURITY_ATTRIBUTES security, DWORD disposition, DWORD flags, HANDLE template_file) {
    char root[MAX_PATH], temp[MAX_PATH];
    BOOL writing = (access & (GENERIC_WRITE | FILE_WRITE_DATA | FILE_APPEND_DATA | DELETE)) != 0;
    if ((writing || disposition != OPEN_EXISTING) &&
        (!lab_root(root) || !inside_lab(path, root, temp))) {
        SetLastError(ERROR_ACCESS_DENIED);
        return INVALID_HANDLE_VALUE;
    }
    unsigned slot = rewind_slot(path, root);
    if (!slot) {
#ifdef FVP_RW_MEMORY
        int normal = writing ? ordinary_slot(path) : -1;
        if (normal >= 0) ordinary_history('B', normal, path);
#endif
        HANDLE file = CreateFileA(path, access, share, security, disposition, flags, template_file);
#ifdef FVP_RW_MEMORY
        if (normal >= 0 && file != INVALID_HANDLE_VALUE) {
            AcquireSRWLockExclusive(&pending_lock);
            for (unsigned i = 0; i < ARRAYSIZE(pending); ++i) {
                if (!pending[i].handle) {
                    pending[i].handle = file;
                    pending[i].writing = TRUE;
                    pending[i].slot = normal;
                    strcpy(pending[i].temporary, temp);
                    break;
                }
            }
            ReleaseSRWLockExclusive(&pending_lock);
        }
#endif
        return file;
    }
#ifdef FVP_RW_MEMORY
    if (writing || disposition != OPEN_EXISTING) {
        SetLastError(ERROR_ACCESS_DENIED);
        return INVALID_HANDLE_VALUE;
    }
    return memory_open(slot - FVP_RW_STORE_FIRST);
#endif
    if (!temp_file(root, temp)) return INVALID_HANDLE_VALUE;
    if ((disposition == OPEN_EXISTING || disposition == OPEN_ALWAYS) && !exchange('R', slot, temp, NULL)
        && disposition == OPEN_EXISTING) {
        DeleteFileA(temp);
        SetLastError(ERROR_FILE_NOT_FOUND);
        return INVALID_HANDLE_VALUE;
    }
    HANDLE file = CreateFileA(temp, access, share, security, OPEN_EXISTING, flags, template_file);
    if (file == INVALID_HANDLE_VALUE) {
        DWORD status = GetLastError();
        DeleteFileA(temp);
        SetLastError(status);
        return file;
    }
    AcquireSRWLockExclusive(&pending_lock);
    for (unsigned i = 0; i < sizeof(pending) / sizeof(pending[0]); ++i) {
        if (!pending[i].handle) {
            pending[i].handle = file;
            pending[i].writing = writing;
            pending[i].slot = slot;
            strcpy(pending[i].temporary, temp);
            ReleaseSRWLockExclusive(&pending_lock);
            return file;
        }
    }
    ReleaseSRWLockExclusive(&pending_lock);
    CloseHandle(file);
    DeleteFileA(temp);
    SetLastError(ERROR_TOO_MANY_OPEN_FILES);
    return INVALID_HANDLE_VALUE;
}

__declspec(dllexport) BOOL WINAPI rw_close(HANDLE handle) {
#ifdef FVP_RW_MEMORY
    BOOL closed;
    if (memory_close(handle, &closed)) return closed;
#endif
    Pending request = {0};
    AcquireSRWLockExclusive(&pending_lock);
    for (unsigned i = 0; i < sizeof(pending) / sizeof(pending[0]); ++i) {
        if (pending[i].handle == handle && handle) {
            request = pending[i];
            pending[i].handle = NULL;
            break;
        }
    }
    ReleaseSRWLockExclusive(&pending_lock);
    BOOL ok = CloseHandle(handle);
    if (!request.handle) return ok;
#ifdef FVP_RW_MEMORY
    if (ok) ordinary_history('S', request.slot, request.temporary);
    return ok;
#endif
    DWORD status = GetLastError();
    if (ok && request.writing && !exchange('W', request.slot, request.temporary, NULL)) {
        ok = FALSE;
        status = ERROR_WRITE_FAULT;
    }
    DeleteFileA(request.temporary);
    SetLastError(status);
    return ok;
}

__declspec(dllexport) HANDLE WINAPI rw_find(LPCSTR path, LPWIN32_FIND_DATAA output) {
    char root[MAX_PATH], temp[MAX_PATH];
    unsigned slot = rewind_slot(path, root);
    if (!slot) return FindFirstFileA(path, output);
#ifdef FVP_RW_MEMORY
    DWORD size = memory_size(slot - FVP_RW_STORE_FIRST);
    if (!size) {
        SetLastError(ERROR_FILE_NOT_FOUND);
        return INVALID_HANDLE_VALUE;
    }
    // Supply a real find handle for the engine to close, without creating a placeholder file.
    snprintf(temp, sizeof temp, "%s\\%s", root, FVP_RW_ENGINE_EXE);
    HANDLE h = FindFirstFileA(temp, output);
#else
    DWORD size = 0;
    if (!exchange('Q', slot, NULL, &size) || !temp_file(root, temp)) {
        SetLastError(ERROR_FILE_NOT_FOUND);
        return INVALID_HANDLE_VALUE;
    }
    HANDLE h = FindFirstFileA(temp, output);
    DeleteFileA(temp);
#endif
    if (h != INVALID_HANDLE_VALUE) {
        snprintf(output->cFileName, MAX_PATH, "s%03u.bin", slot - FVP_RW_STORE_FIRST + FVP_RW_NATIVE_FIRST);
        output->cAlternateFileName[0] = 0;
        output->nFileSizeLow = size;
    }
    return h;
}

__declspec(dllexport) BOOL WINAPI rw_delete(LPCSTR path) {
    char root[MAX_PATH], absolute[MAX_PATH];
    if (!lab_root(root) || !inside_lab(path, root, absolute)) { SetLastError(ERROR_ACCESS_DENIED); return FALSE; }
    unsigned slot = rewind_slot(path, root);
    if (!slot) {
        BOOL ok = DeleteFileA(path);
#ifdef FVP_RW_MEMORY
        int normal = ordinary_slot(path);
        if (ok && normal >= 0) ordinary_history('X', normal, path);
#endif
        return ok;
    }
#ifdef FVP_RW_MEMORY
    if (memory_discard(slot - FVP_RW_STORE_FIRST)) return TRUE;
#else
    if (exchange('D', slot, NULL, NULL)) return TRUE;
#endif
    SetLastError(ERROR_FILE_NOT_FOUND);
    return FALSE;
}

__declspec(dllexport) BOOL WINAPI rw_copy(LPCSTR from, LPCSTR to, BOOL fail_if_exists) {
    char root[MAX_PATH], absolute[MAX_PATH];
    if (!lab_root(root) || !inside_lab(to, root, absolute)) { SetLastError(ERROR_ACCESS_DENIED); return FALSE; }
    return CopyFileA(from, to, fail_if_exists);
}
