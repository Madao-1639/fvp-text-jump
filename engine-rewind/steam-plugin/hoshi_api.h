#ifndef FVP_HOSHI_API_H
#define FVP_HOSHI_API_H

#include <stdint.h>

/* ABI v1, x86 cdecl. See Madao-1639/Hoshizora_no_Memoria_CN_HD_Port
   v0.2.0-beta.2, include/hoshi_plugin.h. The host owns all input strings. */
typedef struct {
    uint32_t abi_version, struct_size;
    const char *game_dir, *exe_path, *scn_path;
    uintptr_t exe_base;
    void (__cdecl *log)(int level, const char *message);
} HoshiHostApi;

_Static_assert(sizeof(HoshiHostApi) == 28, "HoshiMemo plugin requires x86 ABI v1");
enum { HOSHI_LOG_INFO = 0, HOSHI_LOG_WARN = 1, HOSHI_LOG_ERROR = 2 };

#endif
