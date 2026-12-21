#ifndef FVP_REWIND_CORE_H
#define FVP_REWIND_CORE_H

#include <windows.h>
#include <stdint.h>

/* One immutable layout per script family. No paths or loader state here. */
typedef struct {
    const char *exe;
    uint32_t globals;
    enum { LABEL_GBK, LABEL_MAIN, LABEL_FINALE } labels;
} RewindProfile;

const RewindProfile *rewind_profile(const char *exe);

/* Little-endian packet from the verified script, shared by both adapters. */
typedef struct {
    uint32_t route, globals, hits[5], click, selected, slots, ages;
} RewindLayout;
_Static_assert(sizeof(RewindLayout) == 44, "layout packet size");
BOOL rewind_layout_valid(const RewindProfile *profile, const RewindLayout *layout);
BOOL rewind_decode(const char *wire, RewindLayout *layout);

typedef struct {
    uint8_t type;
    uint8_t padding[3];
    int value;
} Value;

typedef struct {
    const char *speaker;
    const char *text;
    int voice;
} HistoryRow;

typedef void (__thiscall *Syscall)(void *, const Value *);
typedef void (__thiscall *CreateSnapshot)(void *);
typedef void (__thiscall *RenderFrame)(void *, int, int);
typedef Value *(__thiscall *Lookup)(void *, int);
typedef int (__thiscall *HitTest)(void *, int, int);

typedef struct {
    Syscall input, hit, history;
    RenderFrame render;
    CreateSnapshot capture;
    Lookup lookup;
    HitTest test;
    unsigned char **owner;
} RewindEngine;

RewindEngine rewind_bindings(unsigned char *base);

typedef struct {
    const void *data;
    DWORD capacity;
    DWORD used;
} Snapshot;

/* The legacy lab's full-file mode is optional. Never fall back to disk on Steam. */
typedef struct {
    BOOL (*available)(unsigned index);
    BOOL (*write)(unsigned index, const Snapshot *snapshot);
    void (*discard)(unsigned index);
} RewindDisk;

typedef struct {
    const RewindDisk *disk;
    BOOL (*active)(void);
    BOOL (*stage_load)(void);
    void (*log)(const char *event, unsigned tag, unsigned value);
} RewindHost;

typedef struct {
    const void *input, *hit, *history, *render, *capture;
} RewindCallbacks;

const RewindCallbacks *rewind_init(RewindEngine engine, const RewindProfile *profile,
                                   const RewindLayout *layout,
                                   const RewindHost *host, BOOL tracing);
BOOL ordinary_history(char command, unsigned slot, const char *path);

#endif
