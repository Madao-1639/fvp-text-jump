#ifndef FVP_FILES_H
#define FVP_FILES_H
#include <windows.h>

/* Private IO services for the bundled snapshot provider only. The host
   supplies normal Win32 behavior when no provider is active. */
typedef struct {
    HANDLE (WINAPI *open)(LPCSTR,DWORD,DWORD,LPSECURITY_ATTRIBUTES,DWORD,DWORD,HANDLE);
    BOOL (WINAPI *close)(HANDLE);
    HANDLE (WINAPI *find)(LPCSTR,LPWIN32_FIND_DATAA);
    BOOL (WINAPI *remove)(LPCSTR);
    BOOL (WINAPI *copy)(LPCSTR,LPCSTR,BOOL);
    BOOL (WINAPI *read)(HANDLE,void *,DWORD,DWORD *,OVERLAPPED *);
    DWORD (WINAPI *size)(HANDLE,DWORD *);
    DWORD (WINAPI *seek)(HANDLE,LONG,LONG *,DWORD);
} FvpFiles;
#endif
