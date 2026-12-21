#ifndef FVP_PLUGIN_H
#define FVP_PLUGIN_H

#include <windows.h>
#include <stdint.h>

/* FVP seven-game x86 interface, independent of the Steam HoshiPlugin ABI.
   Called once on the game's startup thread, outside DllMain. All strings are
   borrowed until process exit. Only install plugins from trusted authors. */
#define FVP_PLUGIN_ABI 1
typedef struct FvpHost {
    uint32_t abi_version, struct_size;
    const char *game_id;
    const char *engine_exe;
    const char *plugin_id;
    const wchar_t *game_root;
    void (__cdecl *log)(const char *plugin_id, const char *event);
    void *reserved; /* Always NULL for extensions. */
} FvpHost;

typedef int (__cdecl *FvpInit)(const FvpHost *host);
#ifndef FVP_BUILD_HOST
#ifdef __cplusplus
extern "C" {
#endif
__declspec(dllexport) int __cdecl FvpPlugin_Init(const FvpHost *host);
#ifdef __cplusplus
}
#endif
#endif
#endif
