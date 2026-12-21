#include "fvp_plugin.h"
#include <string.h>

/* Opt-in system DPI awareness. Never override an existing manifest. */
int __cdecl FvpPlugin_Init(const FvpHost *host) {
    if (!host || host->abi_version != FVP_PLUGIN_ABI || host->struct_size < sizeof *host ||
        strcmp(host->plugin_id, "HighDPI")) return 1;
    return IsProcessDPIAware() || SetProcessDPIAware() || IsProcessDPIAware() ? 0 : 2;
}
