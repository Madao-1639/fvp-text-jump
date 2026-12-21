#define WIN32_LEAN_AND_MEAN
#include "snapshot_memory.h"
#include <stdint.h>
#include <limits.h>
#include <stdio.h>
#include <string.h>

enum { STORE_FIRST = 600, RAW_QUEUE_BUDGET = 40 * 1024 * 1024 };

typedef struct {
    LONG references;
    DWORD size;
    unsigned char bytes[];
} Blob;

typedef struct Slot {
    unsigned tag;
    wchar_t label[144];
    Blob *raw;
    struct Slot *older, *newer;
} Slot;

static SRWLOCK lock = SRWLOCK_INIT;
static INIT_ONCE initialized = INIT_ONCE_STATIC_INIT;
static char pipe_name[MAX_PATH];
static HANDLE service;
static HANDLE changed;
static Slot *first, *last;
static unsigned next_tag;
static size_t queued_bytes;
static unsigned truncate_after;

static Blob *prepared;

static Blob *opened;
static HANDLE opened_handle;
static DWORD cursor;

static Blob *new_blob(DWORD size) {
    if (!size || size > SNAPSHOT_MAX) return NULL;
    Blob *blob = HeapAlloc(GetProcessHeap(), 0, sizeof(*blob) + size);
    if (blob) {
        blob->references = 1;
        blob->size = size;
    }
    return blob;
}

static void release_blob(Blob *blob) {
    if (blob && !InterlockedDecrement(&blob->references)) HeapFree(GetProcessHeap(), 0, blob);
}

static void clear_raw(Slot *slot) {
    if (!slot->raw) return;
    queued_bytes -= slot->raw->size;
    release_blob(slot->raw);
    slot->raw = NULL;
}

static HANDLE open_transport(void) {
    if (service && WaitForSingleObject(service, 0) != WAIT_TIMEOUT) return INVALID_HANDLE_VALUE;
    HANDLE pipe = CreateFileA(pipe_name, GENERIC_READ | GENERIC_WRITE, 0, NULL, OPEN_EXISTING, 0, NULL);
    if (pipe == INVALID_HANDLE_VALUE && GetLastError() == ERROR_PIPE_BUSY && WaitNamedPipeA(pipe_name, 1000))
        pipe = CreateFileA(pipe_name, GENERIC_READ | GENERIC_WRITE, 0, NULL, OPEN_EXISTING, 0, NULL);
    if (pipe != INVALID_HANDLE_VALUE) {
        DWORD mode = PIPE_READMODE_MESSAGE;
        ULONG server;
        if ((service && (!GetNamedPipeServerProcessId(pipe, &server) ||
                         server != GetProcessId(service))) ||
            !SetNamedPipeHandleState(pipe, &mode, NULL, NULL)) {
            CloseHandle(pipe);
            return INVALID_HANDLE_VALUE;
        }
    }
    return pipe;
}

static BOOL send_message(HANDLE pipe, const void *message, DWORD length) {
    DWORD written = 0;
    return WriteFile(pipe, message, length, &written, NULL) && written == length;
}

static BOOL read_message(HANDLE pipe, void *message, DWORD length) {
    DWORD read = 0;
    return ReadFile(pipe, message, length, &read, NULL) && read == length;
}

static Slot *find_tag(unsigned tag) {
    for (Slot *s = last; s && s->tag >= tag; s = s->older)
        if (s->tag == tag) return s;
    return NULL;
}

static void unlink_slot(Slot *s) {
    if (s->older) s->older->newer = s->newer;
    else first = s->newer;
    if (s->newer) s->newer->older = s->older;
    else last = s->older;
    clear_raw(s);
    HeapFree(GetProcessHeap(), 0, s);
}

static Slot *oldest_pending(void) {
    for (Slot *s = first; s; s = s->newer)
        if (s->raw) return s;
    return NULL;
}

/* Never offer a previous save's F7 entries if its successor cannot be
   matched. Keep next_tag monotonic across loads and pending worker replies. */
void memory_clear_timeline(void) {
    AcquireSRWLockExclusive(&lock);
    while (last) unlink_slot(last);
    truncate_after = 0;
    ReleaseSRWLockExclusive(&lock);
}

static BOOL request(HANDLE pipe, char command, unsigned tag) {
    char buffer[32];
    int length = snprintf(buffer, sizeof buffer, "%c %u", command, tag);
    return send_message(pipe, buffer, length);
}

static DWORD WINAPI compress_worker(void *unused) {
    (void)unused;
    while (WaitForSingleObject(changed, INFINITE) == WAIT_OBJECT_0) {
        for (;;) {
            AcquireSRWLockExclusive(&lock);
            unsigned cut = truncate_after;
            Slot *slot = cut ? NULL : oldest_pending();
            if (!cut && !slot) {
                ReleaseSRWLockExclusive(&lock);
                break;
            }
            unsigned tag = cut ? cut : slot->tag;
            Blob *blob = cut ? NULL : slot->raw;
            if (blob) InterlockedIncrement(&blob->references);
            ReleaseSRWLockExclusive(&lock);
            HANDLE pipe = open_transport();
            unsigned floor = 0;
            BOOL ok = FALSE;
            if (pipe != INVALID_HANDLE_VALUE) {
                if (cut) {
                    char ack;
                    ok = request(pipe, 'D', tag) && read_message(pipe, &ack, 1) && ack == 'Y';
                } else {
                    ok = request(pipe, 'W', tag) && send_message(pipe, blob->bytes, blob->size) &&
                         read_message(pipe, &floor, sizeof floor);
                }
                CloseHandle(pipe);
            }
            AcquireSRWLockExclusive(&lock);
            if (ok && cut && truncate_after == cut) truncate_after = 0;
            if (ok && !cut) {
                slot = find_tag(tag);
                if (slot) clear_raw(slot);
                while (first && !first->raw && (floor ? first->tag < floor : first->tag <= tag))
                    unlink_slot(first);
            }
            ReleaseSRWLockExclusive(&lock);
            release_blob(blob);
            if (!ok) {
                if (service && WaitForSingleObject(service, 200) != WAIT_TIMEOUT) return 0;
                if (!service) Sleep(200);
            }
        }
    }
    return 0;
}

static BOOL CALLBACK start_worker(INIT_ONCE *once, void *parameter, void **context) {
    (void)once;
    (void)parameter;
    (void)context;
    if (!service) {
#ifdef FVP_HOST_PLUGIN
        return FALSE; /* The plugin must bind its own child before use. */
#else
        DWORD length = GetEnvironmentVariableA("FVP_BENCH_PIPE", pipe_name, sizeof pipe_name);
        if (!length || length >= sizeof pipe_name) return TRUE;
#endif
    }
    changed = CreateEventW(NULL, FALSE, FALSE, NULL);
    if (!changed) return FALSE;
    HANDLE thread = CreateThread(NULL, 0, compress_worker, NULL, 0, NULL);
    if (!thread) {
        CloseHandle(changed);
        changed = NULL;
        return FALSE;
    }
    SetThreadPriority(thread, THREAD_PRIORITY_BELOW_NORMAL);
    CloseHandle(thread);
    return TRUE;
}

BOOL memory_enabled(void) {
    return InitOnceExecuteOnce(&initialized, start_worker, NULL, NULL) && changed;
}

BOOL memory_connect(const char *pipe, HANDLE process) {
    if (!process || !pipe || !*pipe || strlen(pipe) >= sizeof pipe_name || changed) return FALSE;
    strcpy(pipe_name, pipe);
    service = process;
    return memory_enabled();
}

BOOL memory_read_layout(void *packet, DWORD size) {
    if (!service || !packet) return FALSE;
    HANDLE pipe = open_transport();
    if (pipe == INVALID_HANDLE_VALUE) return FALSE;
    BOOL ok = request(pipe, 'P', 0) && read_message(pipe, packet, size);
    CloseHandle(pipe);
    return ok;
}

unsigned memory_capture(const wchar_t *label, const void *data, DWORD size) {
    if (!memory_enabled() || next_tag == UINT_MAX) return 0;
    Slot *slot = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof *slot);
    if (!slot) return 0;
    slot->raw = new_blob(size);
    if (!slot->raw) {
        HeapFree(GetProcessHeap(), 0, slot);
        return 0;
    }
    memcpy(slot->raw->bytes, data, size);
    lstrcpynW(slot->label, label, ARRAYSIZE(slot->label));
    unsigned tag = ++next_tag;
    slot->tag = tag;
    AcquireSRWLockExclusive(&lock);
    while (queued_bytes + size > RAW_QUEUE_BUDGET) unlink_slot(oldest_pending());
    slot->older = last;
    if (last) last->newer = slot;
    else first = slot;
    last = slot;
    queued_bytes += size;
    ReleaseSRWLockExclusive(&lock);
    SetEvent(changed);
    return tag;
}

typedef struct { unsigned tag; wchar_t label[144]; } HistoryEntry;

BOOL memory_history(char command, unsigned slot, const char *path, unsigned *rows) {
    if (!memory_enabled() || slot >= 800) return FALSE;
    // Drain outstanding writes and branch truncation before switching timelines.
    DWORD start = GetTickCount();
    for (;;) {
        AcquireSRWLockExclusive(&lock);
        if ((command != 'S' && command != 'L') || (!oldest_pending() && !truncate_after)) break;
        ReleaseSRWLockExclusive(&lock);
        if (GetTickCount() - start >= 10000 ||
            (service && WaitForSingleObject(service, 0) != WAIT_TIMEOUT)) return FALSE;
        Sleep(2);
    }
    HANDLE pipe = open_transport();
    BOOL ok = pipe != INVALID_HANDLE_VALUE && request(pipe, command, slot) &&
              send_message(pipe, path, (DWORD)strlen(path));
    DWORD size = 400;
    unsigned char *data = NULL;
    if (ok && command == 'S') {
        for (Slot *s = first; s; s = s->newer) size += sizeof(HistoryEntry);
        data = HeapAlloc(GetProcessHeap(), 0, size);
        ok = data != NULL;
        if (ok) {
            memcpy(data, rows, 400);
            HistoryEntry *entry = (HistoryEntry *)(data + 400);
            for (Slot *s = first; s; s = s->newer, ++entry) {
                entry->tag = s->tag;
                memcpy(entry->label, s->label, sizeof entry->label);
            }
            ok = send_message(pipe, data, size);
        }
    }
    if (ok && command == 'L') {
        ok = read_message(pipe, &size, 4) && size >= 400 && size <= (32u << 20) &&
             (size - 400) % sizeof(HistoryEntry) == 0;
        if (ok) data = HeapAlloc(GetProcessHeap(), 0, size);
        ok = ok && data && read_message(pipe, data, size);
        while (last) unlink_slot(last);
        memset(rows, 0, 400);
        if (ok) {
            memcpy(rows, data, 400);
            for (DWORD pos = 400; pos < size; pos += sizeof(HistoryEntry)) {
                HistoryEntry *entry = (HistoryEntry *)(data + pos);
                Slot *s = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof *s);
                if (!s) { ok = FALSE; break; }
                s->tag = entry->tag;
                memcpy(s->label, entry->label, sizeof s->label);
                s->label[143] = 0;
                if (next_tag < s->tag) next_tag = s->tag;
                s->older = last;
                if (last) last->newer = s; else first = s;
                last = s;
            }
        }
    } else if (ok) {
        char ack;
        ok = read_message(pipe, &ack, 1) && ack == 'Y';
    }
    if (data) HeapFree(GetProcessHeap(), 0, data);
    if (pipe != INVALID_HANDLE_VALUE) CloseHandle(pipe);
    ReleaseSRWLockExclusive(&lock);
    return ok;
}

unsigned memory_select(HWND owner) {
    enum { PAGE = 32, OLDER = PAGE+1, NEWER = PAGE+2 };
    unsigned offset = 0;
    POINT mouse;
    GetCursorPos(&mouse);
    for (;;) {
        HMENU menu = CreatePopupMenu();
        if (!menu) return 0;
        unsigned ids[PAGE], count = 0;
        AcquireSRWLockShared(&lock);
        Slot *s = last;
        for (unsigned i = 0; s && i < offset; ++i) s = s->older;
        for (; s && count < PAGE; s = s->older) {
            ids[count] = s->tag;
            AppendMenuW(menu, MF_STRING, ++count, s->label);
        }
        BOOL more = s != NULL;
        ReleaseSRWLockShared(&lock);
        if (!count) AppendMenuW(menu, MF_GRAYED, 0, L"暂无可回跳的台词");
        if (more) AppendMenuW(menu, MF_STRING, OLDER, L"更早的台词");
        if (offset) AppendMenuW(menu, MF_STRING, NEWER, L"较新的台词");
        unsigned cmd = TrackPopupMenu(menu, TPM_RETURNCMD | TPM_NONOTIFY | TPM_RIGHTBUTTON,
                                      mouse.x, mouse.y, 0, owner, NULL);
        DestroyMenu(menu);
        if (cmd == OLDER) offset += PAGE;
        else if (cmd == NEWER) offset -= PAGE;
        else return cmd && cmd <= count ? ids[cmd-1] : 0;
    }
}

void memory_branch(unsigned tag) {
    AcquireSRWLockExclusive(&lock);
    while (last && last->tag > tag) unlink_slot(last);
    if (!truncate_after || tag < truncate_after) truncate_after = tag;
    ReleaseSRWLockExclusive(&lock);
    SetEvent(changed);
}

DWORD memory_size(unsigned index) {
    AcquireSRWLockShared(&lock);
    DWORD size = !index && prepared ? prepared->size : 0;
    ReleaseSRWLockShared(&lock);
    return size;
}

BOOL memory_discard(unsigned index) {
    (void)index;
    return FALSE;
}

BOOL memory_prepare_load(unsigned tag) {
    AcquireSRWLockShared(&lock);
    Slot *slot = find_tag(tag);
    BOOL exists = slot != NULL;
    Blob *blob = slot ? slot->raw : NULL;
    if (blob) InterlockedIncrement(&blob->references);
    ReleaseSRWLockShared(&lock);
    if (!exists) return FALSE;
    if (!blob) {
        HANDLE pipe = open_transport();
        if (pipe == INVALID_HANDLE_VALUE) return FALSE;
        DWORD length = 0;
        if (request(pipe, 'R', tag) && read_message(pipe, &length, sizeof length)) {
            blob = new_blob(length);
            if (blob && !read_message(pipe, blob->bytes, length)) {
                release_blob(blob);
                blob = NULL;
            }
        }
        CloseHandle(pipe);
        if (!blob) return FALSE;
    }
    AcquireSRWLockExclusive(&lock);
    release_blob(prepared);
    prepared = blob;
    ReleaseSRWLockExclusive(&lock);
    return TRUE;
}

/* Steam loads into a process-heap buffer. Allocate before asking the VM to
   load so an allocation failure cannot consume a real save slot. */
BOOL memory_copy_load(void **data, DWORD *size) {
    AcquireSRWLockShared(&lock);
    void *copy = prepared ? HeapAlloc(GetProcessHeap(), 0, prepared->size) : NULL;
    if (copy) {
        memcpy(copy, prepared->bytes, prepared->size);
        *size = prepared->size;
        *data = copy;
    }
    ReleaseSRWLockShared(&lock);
    return copy != NULL;
}

void memory_finish_load(void) {
    AcquireSRWLockExclusive(&lock);
    release_blob(prepared);
    prepared = NULL;
    ReleaseSRWLockExclusive(&lock);
}

HANDLE memory_open(unsigned index) {
    AcquireSRWLockExclusive(&lock);
    HANDLE handle = INVALID_HANDLE_VALUE;
    if (prepared && index == 0 && !opened_handle) {
        handle = CreateEventW(NULL, FALSE, FALSE, NULL);
        if (handle) {
            opened_handle = handle;
            opened = prepared;
            InterlockedIncrement(&opened->references);
            cursor = 0;
        } else {
            handle = INVALID_HANDLE_VALUE;
        }
    } else {
        SetLastError(ERROR_FILE_NOT_FOUND);
    }
    ReleaseSRWLockExclusive(&lock);
    return handle;
}

BOOL memory_close(HANDLE handle, BOOL *closed) {
    AcquireSRWLockExclusive(&lock);
    BOOL is_memory = opened_handle && handle == opened_handle;
    if (is_memory) {
        opened_handle = NULL;
        release_blob(opened);
        opened = NULL;
        *closed = CloseHandle(handle);
    }
    ReleaseSRWLockExclusive(&lock);
    return is_memory;
}

#ifndef FVP_HOST_PLUGIN
__declspec(dllexport) BOOL WINAPI rw_read(HANDLE handle, void *data, DWORD bytes, DWORD *read, OVERLAPPED *overlap) {
    AcquireSRWLockExclusive(&lock);
    if (!opened_handle || handle != opened_handle) {
        ReleaseSRWLockExclusive(&lock);
        return ReadFile(handle, data, bytes, read, overlap);
    }
    if (read) *read = 0;
    if (overlap || !read || (!data && bytes)) {
        ReleaseSRWLockExclusive(&lock);
        SetLastError(ERROR_INVALID_PARAMETER);
        return FALSE;
    }
    DWORD available = cursor < opened->size ? opened->size - cursor : 0;
    *read = bytes < available ? bytes : available;
    if (*read) memcpy(data, opened->bytes + cursor, *read);
    cursor += *read;
    ReleaseSRWLockExclusive(&lock);
    return TRUE;
}

__declspec(dllexport) DWORD WINAPI rw_size(HANDLE handle, DWORD *high) {
    AcquireSRWLockShared(&lock);
    if (!opened_handle || handle != opened_handle) {
        ReleaseSRWLockShared(&lock);
        return GetFileSize(handle, high);
    }
    DWORD size = opened->size;
    if (high) *high = 0;
    ReleaseSRWLockShared(&lock);
    return size;
}

__declspec(dllexport) DWORD WINAPI rw_seek(HANDLE handle, LONG distance, LONG *high, DWORD mode) {
    AcquireSRWLockExclusive(&lock);
    if (!opened_handle || handle != opened_handle) {
        ReleaseSRWLockExclusive(&lock);
        return SetFilePointer(handle, distance, high, mode);
    }
    LARGE_INTEGER offset;
    offset.LowPart = distance;
    offset.HighPart = high ? *high : (distance < 0 ? -1 : 0);
    DWORD base = mode == FILE_END ? opened->size : mode == FILE_CURRENT ? cursor : 0;
    if (mode > FILE_END || offset.QuadPart < -(int64_t)base ||
        offset.QuadPart > UINT32_MAX - (int64_t)base) {
        ReleaseSRWLockExclusive(&lock);
        SetLastError(ERROR_INVALID_PARAMETER);
        return INVALID_SET_FILE_POINTER;
    }
    DWORD result = cursor = (DWORD)(base + offset.QuadPart);
    if (high) *high = 0;
    ReleaseSRWLockExclusive(&lock);
    SetLastError(ERROR_SUCCESS);
    return result;
}
#endif
