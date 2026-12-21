#ifndef FVP_STEAM_PLUGIN_H
#define FVP_STEAM_PLUGIN_H
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include "hoshi_api.h"
#include "rewind_core.h"

typedef void (__cdecl *PortLog)(int, const char *);

BOOL steam_start(const wchar_t *game, PortLog log);
BOOL steam_active(void);
void steam_cancel(void);
BOOL steam_attach(unsigned char *base, const wchar_t *game, PortLog log);

#endif
