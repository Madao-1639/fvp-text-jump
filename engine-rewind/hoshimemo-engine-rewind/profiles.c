#include "rewind_core.h"
#include <string.h>

/* The current FVP HD executables share these native entry points. The
   adapter checks its own build and registration sites before activation. */
RewindEngine rewind_bindings(unsigned char *base) {
    if (!base) return (RewindEngine){0};
    return (RewindEngine){
        .input = (Syscall)(base + 0x37750),
        .hit = (Syscall)(base + 0x3b9c0),
        .history = (Syscall)(base + 0x3a5e0),
        .render = (RenderFrame)(base + 0x38d20),
        .capture = (CreateSnapshot)(base + 0x3de90),
        .lookup = (Lookup)(base + 0x44510),
        .test = (HitTest)(base + 0x3b8d0),
        .owner = (unsigned char **)(base + 0x81368)
    };
}

static const RewindProfile layouts[] = {
    {"Hoshimemo_HD.exe",         3067, LABEL_GBK},
    {"HoshimemoEH_HD.exe",       3450, LABEL_GBK},
    {"iroseka_HD.exe",           3020, LABEL_GBK},
    {"irohika_HD.exe",           3197, LABEL_GBK},
    {"akaseka_HD.exe",           3668, LABEL_GBK},
    {"WhiteEternity_FHD.exe",    3927, LABEL_MAIN},
    {"AstralAir_FHD_Finale.exe", 4748, LABEL_FINALE},
};

const RewindProfile *rewind_profile(const char *exe) {
    for (unsigned i = 0; i < ARRAYSIZE(layouts); ++i)
        if (exe && !_stricmp(layouts[i].exe, exe)) return &layouts[i];
    return NULL;
}

BOOL rewind_layout_valid(const RewindProfile *p, const RewindLayout *s) {
    if (!p || !s || p->globals != s->globals || (s->route != 1 && s->route != 2) ||
        s->hits[0] < 11 || s->click >= (64u << 20) || s->hits[4] >= s->click ||
        !s->selected || !s->slots || !s->ages || s->selected >= p->globals ||
        s->slots >= p->globals || s->ages >= p->globals || s->slots == s->ages ||
        s->selected == s->slots || s->selected == s->ages) return FALSE;
    for (unsigned i = 1; i < ARRAYSIZE(s->hits); ++i)
        if (s->hits[i] <= s->hits[i-1] || s->hits[i] - s->hits[i-1] < 40) return FALSE;
    return s->click - s->hits[4] > 33;
}

BOOL rewind_decode(const char *wire, RewindLayout *layout) {
    if (!wire || !layout || strlen(wire) != 2 * sizeof *layout) return FALSE;
    const char *digits = "0123456789abcdef";
    for (size_t i = 0; i < sizeof *layout; ++i) {
        const char *hi = strchr(digits, wire[i*2]);
        const char *lo = strchr(digits, wire[i*2+1]);
        if (!hi || !lo) return FALSE;
        ((unsigned char *)layout)[i] = (unsigned char)((hi-digits)*16 + (lo-digits));
    }
    return TRUE;
}
