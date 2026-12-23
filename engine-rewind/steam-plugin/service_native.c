/* Native rewind service for the HoshiMemo Steam plugin.
 * Keeps the existing SQLite history format and storage rules while avoiding
 * the bundled Python runtime. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <bcrypt.h>
#include <shlobj.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
#include "miniz.h"

enum {
    SNAPSHOT_MAX = 16 * 1024 * 1024,
    STORE_BUDGET = 32 * 1024 * 1024,
    DISK_LIMIT = 256 * 1024 * 1024,
    ROWS = 400,
    LABEL_BYTES = 288,
    ENTRY_SIZE = 292,
    PIPE_BUF = 64 * 1024
};

/* Minimal SQLite ABI loaded from the Windows system winsqlite3.dll.
   The Windows system DLL exports these functions with __stdcall. */
typedef struct sqlite3 sqlite3;
typedef struct sqlite3_stmt sqlite3_stmt;
typedef long long sqlite3_int64;
typedef void (*sqlite3_destructor_type)(void *);
#define SQLITE_TRANSIENT ((sqlite3_destructor_type)-1)
#define SQLITE_OK 0
#define SQLITE_ROW 100
#define SQLITE_DONE 101
#define SQLITE_NULL 5

static struct {
    int (__stdcall *open)(const char *, sqlite3 **);
    int (__stdcall *close)(sqlite3 *);
    int (__stdcall *prepare_v2)(sqlite3 *, const char *, int, sqlite3_stmt **, const char **);
    int (__stdcall *step)(sqlite3_stmt *);
    int (__stdcall *finalize)(sqlite3_stmt *);
    int (__stdcall *reset)(sqlite3_stmt *);
    int (__stdcall *clear_bindings)(sqlite3_stmt *);
    int (__stdcall *bind_int)(sqlite3_stmt *, int, int);
    int (__stdcall *bind_int64)(sqlite3_stmt *, int, sqlite3_int64);
    int (__stdcall *bind_blob)(sqlite3_stmt *, int, const void *, int, sqlite3_destructor_type);
    int (__stdcall *bind_text)(sqlite3_stmt *, int, const char *, int, sqlite3_destructor_type);
    int (__stdcall *bind_null)(sqlite3_stmt *, int);
    int (__stdcall *column_int)(sqlite3_stmt *, int);
    sqlite3_int64 (__stdcall *column_int64)(sqlite3_stmt *, int);
    const void *(__stdcall *column_blob)(sqlite3_stmt *, int);
    const unsigned char *(__stdcall *column_text)(sqlite3_stmt *, int);
    int (__stdcall *column_bytes)(sqlite3_stmt *, int);
    int (__stdcall *column_type)(sqlite3_stmt *, int);
    int (__stdcall *changes)(sqlite3 *);
    int (__stdcall *exec)(sqlite3 *, const char *, void *, void *, char **);
    void (__stdcall *free)(void *);
    int (__stdcall *busy_timeout)(sqlite3 *, int);
} sql;

static sqlite3 *g_db;
static BCRYPT_ALG_HANDLE g_sha;
static uint32_t g_gear[256];
static const uint32_t g_real_layout[11] = {
    2u, 3067u, 525772u, 525812u, 525852u, 525892u, 525932u, 526565u, 976u, 987u, 984u
};
#ifdef FVP_SERVICE_TEST
static const uint32_t g_test_layout[11] = {
    1u, 3067u, 400u, 445u, 490u, 535u, 580u, 800u, 964u, 987u, 984u
};
#endif
static uint32_t g_layout[11];
static wchar_t g_game[MAX_PATH];
static wchar_t g_save_root[MAX_PATH];
static wchar_t g_state_dir[MAX_PATH];
static HANDLE g_ready, g_cancel, g_host;
static wchar_t g_pipe_name[128];
static volatile LONG g_stopping;

typedef struct BeforeRec {
    char key[32];
    BOOL has;
    unsigned char digest[32];
    struct BeforeRec *next;
} BeforeRec;
static BeforeRec *g_before;

static void *xalloc(size_t n) { return HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, n ? n : 1); }
static void *xrealloc(void *p, size_t n) {
    if (!p) return xalloc(n);
    return HeapReAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, p, n ? n : 1);
}
static void xfree(void *p) { if (p) HeapFree(GetProcessHeap(), 0, p); }
static BOOL ensure_dir(const wchar_t *path) {
    wchar_t tmp[MAX_PATH];
    size_t i, n = wcslen(path);
    if (!n || n >= MAX_PATH) return FALSE;
    wcscpy(tmp, path);
    for (i = 3; i < n; ++i) {
        if (tmp[i] == L'\\') {
            tmp[i] = 0;
            CreateDirectoryW(tmp, NULL);
            tmp[i] = L'\\';
        }
    }
    return CreateDirectoryW(tmp, NULL) || GetLastError() == ERROR_ALREADY_EXISTS;
}

static BOOL sha256_buf(const void *data, size_t len, unsigned char out[32]) {
    BCRYPT_HASH_HANDLE hash = NULL;
    BOOL ok = FALSE;
    if (!g_sha || BCryptCreateHash(g_sha, &hash, NULL, 0, NULL, 0, 0) != 0) return FALSE;
    if (!len || BCryptHashData(hash, (PUCHAR)data, (ULONG)len, 0) == 0)
        if (BCryptFinishHash(hash, out, 32, 0) == 0) ok = TRUE;
    if (hash) BCryptDestroyHash(hash);
    return ok;
}

static BOOL hash_file_w(const wchar_t *path, unsigned char digest[32], BOOL *exists, ULONGLONG *size_out) {
    HANDLE file;
    LARGE_INTEGER size;
    BCRYPT_HASH_HANDLE hash = NULL;
    BYTE buf[16384];
    DWORD n = 0;
    BOOL ok = FALSE;
    if (exists) *exists = FALSE;
    if (size_out) *size_out = 0;
    file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                       NULL, OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, NULL);
    if (file == INVALID_HANDLE_VALUE) {
        DWORD e = GetLastError();
        if (e == ERROR_FILE_NOT_FOUND || e == ERROR_PATH_NOT_FOUND) return TRUE;
        return FALSE;
    }
    if (exists) *exists = TRUE;
    if (!GetFileSizeEx(file, &size)) goto done;
    if (size_out) *size_out = (ULONGLONG)size.QuadPart;
    if (!g_sha || BCryptCreateHash(g_sha, &hash, NULL, 0, NULL, 0, 0) != 0) goto done;
    for (;;) {
        if (!ReadFile(file, buf, sizeof buf, &n, NULL)) goto done;
        if (!n) break;
        if (BCryptHashData(hash, buf, n, 0) != 0) goto done;
    }
    if (BCryptFinishHash(hash, digest, 32, 0) != 0) goto done;
    ok = TRUE;
done:
    if (hash) BCryptDestroyHash(hash);
    CloseHandle(file);
    return ok;
}

static BOOL load_sqlite(void) {
    HMODULE module = LoadLibraryW(L"winsqlite3.dll");
    if (!module) return FALSE;
#define LOAD_SQL(field, name) do { \
    FARPROC proc = GetProcAddress(module, name); \
    if (!proc) return FALSE; \
    memcpy(&sql.field, &proc, sizeof sql.field); \
} while (0)
    LOAD_SQL(open, "sqlite3_open");
    LOAD_SQL(close, "sqlite3_close");
    LOAD_SQL(prepare_v2, "sqlite3_prepare_v2");
    LOAD_SQL(step, "sqlite3_step");
    LOAD_SQL(finalize, "sqlite3_finalize");
    LOAD_SQL(reset, "sqlite3_reset");
    LOAD_SQL(clear_bindings, "sqlite3_clear_bindings");
    LOAD_SQL(bind_int, "sqlite3_bind_int");
    LOAD_SQL(bind_int64, "sqlite3_bind_int64");
    LOAD_SQL(bind_blob, "sqlite3_bind_blob");
    LOAD_SQL(bind_text, "sqlite3_bind_text");
    LOAD_SQL(bind_null, "sqlite3_bind_null");
    LOAD_SQL(column_int, "sqlite3_column_int");
    LOAD_SQL(column_int64, "sqlite3_column_int64");
    LOAD_SQL(column_blob, "sqlite3_column_blob");
    LOAD_SQL(column_text, "sqlite3_column_text");
    LOAD_SQL(column_bytes, "sqlite3_column_bytes");
    LOAD_SQL(column_type, "sqlite3_column_type");
    LOAD_SQL(changes, "sqlite3_changes");
    LOAD_SQL(exec, "sqlite3_exec");
    LOAD_SQL(free, "sqlite3_free");
    LOAD_SQL(busy_timeout, "sqlite3_busy_timeout");
#undef LOAD_SQL
    return TRUE;
}

static BOOL sql_exec(const char *statement) {
    char *err = NULL;
    int rc = sql.exec(g_db, statement, NULL, NULL, &err);
    if (err) sql.free(err);
    return rc == SQLITE_OK;
}

static sqlite3_stmt *sql_prepare(const char *statement) {
    sqlite3_stmt *st = NULL;
    if (sql.prepare_v2(g_db, statement, -1, &st, NULL) != SQLITE_OK) {
        if (st) sql.finalize(st);
        return NULL;
    }
    return st;
}

static BOOL bind_text(sqlite3_stmt *st, int i, const char *s) {
    int rc = s ? sql.bind_text(st, i, s, -1, SQLITE_TRANSIENT) : sql.bind_null(st, i);
    return rc == SQLITE_OK;
}
static BOOL bind_blob(sqlite3_stmt *st, int i, const void *p, int n) {
    static const unsigned char empty = 0;
    int rc;
    if (!p) {
        if (n) return sql.bind_null(st, i) == SQLITE_OK;
        p = &empty;
    }
    rc = sql.bind_blob(st, i, p, n, SQLITE_TRANSIENT);
    return rc == SQLITE_OK;
}
static BOOL bind_i64(sqlite3_stmt *st, int i, long long v) {
    return sql.bind_int64(st, i, (sqlite3_int64)v) == SQLITE_OK;
}
static BOOL bind_int(sqlite3_stmt *st, int i, int v) {
    return sql.bind_int(st, i, v) == SQLITE_OK;
}
static BOOL bind_null(sqlite3_stmt *st, int i) {
    return sql.bind_null(st, i) == SQLITE_OK;
}

static BOOL col_blob_dup(sqlite3_stmt *st, int col, unsigned char **out, int *len) {
    int n;
    const void *p;
    *out = NULL;
    *len = 0;
    if (sql.column_type(st, col) == SQLITE_NULL) return FALSE;
    n = sql.column_bytes(st, col);
    if (n < 0) return FALSE;
    if (!n) return TRUE;
    p = sql.column_blob(st, col);
    if (!p) return FALSE;
    *out = xalloc((size_t)n);
    if (!*out) return FALSE;
    memcpy(*out, p, (size_t)n);
    *len = n;
    return TRUE;
}

static BOOL col_text_dup(sqlite3_stmt *st, int col, char **out) {
    const unsigned char *p = sql.column_text(st, col);
    int n;
    *out = NULL;
    if (!p) return FALSE;
    n = sql.column_bytes(st, col);
    if (n < 0) return FALSE;
    *out = xalloc((size_t)n + 1);
    if (!*out) return FALSE;
    memcpy(*out, p, (size_t)n);
    (*out)[n] = 0;
    return TRUE;
}

static BOOL pragma_i64(const char *statement, long long *value) {
    sqlite3_stmt *st = sql_prepare(statement);
    BOOL ok = FALSE;
    if (!st) return FALSE;
    if (sql.step(st) == SQLITE_ROW) {
        *value = (long long)sql.column_int64(st, 0);
        ok = TRUE;
    }
    sql.finalize(st);
    return ok;
}

static BOOL txn_begin(void) { return sql_exec("BEGIN IMMEDIATE"); }
static BOOL txn_commit(void) { return sql_exec("COMMIT"); }
static void txn_rollback(void) { (void)sql_exec("ROLLBACK"); }

static BOOL open_history(const wchar_t *state_dir) {
    wchar_t history_w[MAX_PATH];
    char history_u[MAX_PATH * 4];
    sqlite3_stmt *st = NULL;
    int n;
    swprintf(history_w, MAX_PATH, L"%ls\\history.sqlite3", state_dir);
    n = WideCharToMultiByte(CP_UTF8, 0, history_w, -1, history_u, (int)sizeof history_u, NULL, NULL);
    if (!n || n > (int)sizeof history_u) return FALSE;
    if (!load_sqlite()) return FALSE;
    int open_rc = sql.open(":memory:", &g_db);
    if (open_rc != SQLITE_OK || !g_db) return FALSE;
    sql.busy_timeout(g_db, 5000);
    if (!sql_exec("PRAGMA page_size = 1024") ||
        !sql_exec("PRAGMA auto_vacuum = FULL") ||
        !sql_exec("CREATE TABLE IF NOT EXISTS blocks (digest BLOB PRIMARY KEY, data BLOB NOT NULL, refs INTEGER NOT NULL) WITHOUT ROWID;"
                  "CREATE TABLE IF NOT EXISTS points (id INTEGER PRIMARY KEY AUTOINCREMENT, slot INTEGER UNIQUE NOT NULL, layout BLOB NOT NULL, size INTEGER NOT NULL, digest BLOB NOT NULL);"
                  "CREATE TABLE IF NOT EXISTS anchors (slot INTEGER PRIMARY KEY, point INTEGER NOT NULL, digest BLOB NOT NULL);"))
        return FALSE;
    st = sql_prepare("ATTACH DATABASE ? AS archive");
    if (!st) return FALSE;
    if (!bind_text(st, 1, history_u) || sql.step(st) != SQLITE_DONE) {
        sql.finalize(st);
        return FALSE;
    }
    sql.finalize(st);
    if (!sql_exec("PRAGMA archive.auto_vacuum = FULL") ||
        !sql_exec("CREATE TABLE IF NOT EXISTS archive.saves(path TEXT PRIMARY KEY, digest BLOB, rows BLOB, stamp INTEGER);"
                  "CREATE TABLE IF NOT EXISTS archive.entries(path TEXT, tag INTEGER, label BLOB, layout BLOB, size INTEGER, digest BLOB, PRIMARY KEY(path,tag));"
                  "CREATE TABLE IF NOT EXISTS archive.blocks(digest BLOB PRIMARY KEY, data BLOB);"
                  "CREATE TABLE IF NOT EXISTS archive.used(path TEXT, digest BLOB, PRIMARY KEY(path,digest));"))
        return FALSE;
    return TRUE;
}

static BOOL drop_saved(const char *key) {
    static const char *const statements[] = {
        "DELETE FROM archive.entries WHERE path=?",
        "DELETE FROM archive.used WHERE path=?",
        "DELETE FROM archive.saves WHERE path=?"
    };
    for (size_t i = 0; i < sizeof statements / sizeof statements[0]; ++i) {
        sqlite3_stmt *st = sql_prepare(statements[i]);
        BOOL ok;
        if (!st) return FALSE;
        ok = bind_text(st, 1, key) && sql.step(st) == SQLITE_DONE;
        sql.finalize(st);
        if (!ok) return FALSE;
    }
    return sql_exec("DELETE FROM archive.blocks WHERE digest NOT IN (SELECT digest FROM archive.used)");
}

static BOOL remove_point_row(long long id, const unsigned char *layout, int layout_len) {
    sqlite3_stmt *st = NULL;
    BOOL ok = FALSE;
    if (!layout || layout_len < 0 || layout_len % 32) return FALSE;
    st = sql_prepare("UPDATE blocks SET refs=refs-1 WHERE digest=?");
    if (!st) return FALSE;
    for (int pos = 0; pos < layout_len; pos += 32) {
        (void)sql.reset(st);
        (void)sql.clear_bindings(st);
        if (!bind_blob(st, 1, layout + pos, 32) || sql.step(st) != SQLITE_DONE) goto done;
    }
    sql.finalize(st);
    st = NULL;
    if (!sql_exec("DELETE FROM blocks WHERE refs<=0")) goto done;
    st = sql_prepare("DELETE FROM points WHERE id=?");
    if (!st || !bind_i64(st, 1, id) || sql.step(st) != SQLITE_DONE) goto done;
    sql.finalize(st);
    st = sql_prepare("DELETE FROM anchors WHERE point=?");
    if (!st || !bind_i64(st, 1, id) || sql.step(st) != SQLITE_DONE) goto done;
    ok = TRUE;
done:
    if (st) sql.finalize(st);
    return ok;
}

static BOOL remove_oldest_point(void) {
    sqlite3_stmt *st = sql_prepare("SELECT id,layout FROM points ORDER BY id LIMIT 1");
    long long id;
    unsigned char *layout = NULL;
    int layout_len = 0;
    BOOL ok = FALSE;
    if (!st) return FALSE;
    if (sql.step(st) != SQLITE_ROW) {
        sql.finalize(st);
        return TRUE;
    }
    id = (long long)sql.column_int64(st, 0);
    if (!col_blob_dup(st, 1, &layout, &layout_len)) {
        sql.finalize(st);
        return FALSE;
    }
    sql.finalize(st);
    ok = remove_point_row(id, layout, layout_len);
    xfree(layout);
    return ok;
}

static BOOL trim_store(void) {
    for (;;) {
        sqlite3_stmt *st = NULL;
        long long points = 0, native = 0, layouts = 0, payload = 0;
        long long pages = 0, freelist = 0, page_size = 0, base, total;
        st = sql_prepare("SELECT count(*), coalesce(sum(size),0), coalesce(sum(length(layout)+48),0) FROM points");
        if (!st || sql.step(st) != SQLITE_ROW) {
            if (st) sql.finalize(st);
            return FALSE;
        }
        points = (long long)sql.column_int64(st, 0);
        native = (long long)sql.column_int64(st, 1);
        layouts = (long long)sql.column_int64(st, 2);
        sql.finalize(st);
        (void)native;
        st = sql_prepare("SELECT count(*), coalesce(sum(length(data)+40),0) FROM blocks");
        if (!st || sql.step(st) != SQLITE_ROW) {
            if (st) sql.finalize(st);
            return FALSE;
        }
        payload = (long long)sql.column_int64(st, 1) + layouts;
        sql.finalize(st);
        if (!pragma_i64("PRAGMA page_count", &pages) ||
            !pragma_i64("PRAGMA freelist_count", &freelist) ||
            !pragma_i64("PRAGMA page_size", &page_size))
            return FALSE;
        base = (pages - freelist) * page_size;
        if (base < payload) base = payload;
        total = base + 384 * points;
        if (!points || total <= STORE_BUDGET) return TRUE;
        if (!remove_oldest_point()) return FALSE;
    }
}

typedef struct {
    const unsigned char *data;
    uint32_t len;
    unsigned char key[32];
} ChunkRec;

typedef struct {
    unsigned char key[32];
    const unsigned char *data;
    uint32_t len;
    int count;
} UniqueRec;

static BOOL put_point(uint32_t slot, const unsigned char *data, uint32_t size) {
    ChunkRec *chunks = NULL;
    UniqueRec *unique = NULL;
    unsigned char *layout = NULL;
    unsigned char digest[32];
    size_t chunk_count = 0, unique_count = 0, cap, start = 0;
    uint32_t rolling = 0;
    BOOL began = FALSE, ok = FALSE;
    long long replaced_id = 0;
    unsigned char *replaced_layout = NULL;
    int replaced_len = 0;
    sqlite3_stmt *st = NULL;
    if (!slot || !data || !size || size > SNAPSHOT_MAX) return FALSE;
    cap = (size_t)(size / 2048) + 2;
    chunks = xalloc(cap * sizeof *chunks);
    if (!chunks) goto done;
    for (size_t offset = 1; offset <= size; ++offset) {
        uint32_t next = (rolling << 1) + g_gear[data[offset - 1]];
        rolling = next;
        size_t csize = offset - start;
        if (csize >= 16384 || (csize >= 2048 && (rolling & 8191) == 0)) {
            if (chunk_count >= cap) goto done;
            chunks[chunk_count].data = data + start;
            chunks[chunk_count].len = (uint32_t)csize;
            if (!sha256_buf(chunks[chunk_count].data, csize, chunks[chunk_count].key)) goto done;
            ++chunk_count;
            start = offset;
            rolling = 0;
        }
    }
    if (start < size) {
        if (chunk_count >= cap) goto done;
        chunks[chunk_count].data = data + start;
        chunks[chunk_count].len = (uint32_t)(size - start);
        if (!sha256_buf(chunks[chunk_count].data, chunks[chunk_count].len, chunks[chunk_count].key)) goto done;
        ++chunk_count;
    }
    if (!chunk_count) goto done;
    layout = xalloc(chunk_count * 32);
    unique = xalloc(chunk_count * sizeof *unique);
    if (!layout || !unique) goto done;
    for (size_t i = 0; i < chunk_count; ++i) {
        memcpy(layout + i * 32, chunks[i].key, 32);
        size_t j;
        for (j = 0; j < unique_count; ++j)
            if (!memcmp(unique[j].key, chunks[i].key, 32)) break;
        if (j == unique_count) {
            memcpy(unique[j].key, chunks[i].key, 32);
            unique[j].data = chunks[i].data;
            unique[j].len = chunks[i].len;
            unique[j].count = 1;
            ++unique_count;
        } else {
            unique[j].count++;
        }
    }
    if (!sha256_buf(data, size, digest)) goto done;
    if (!txn_begin()) goto done;
    began = TRUE;
    st = sql_prepare("SELECT id,layout FROM points WHERE slot=?");
    if (!st || !bind_i64(st, 1, slot)) {
        if (st) sql.finalize(st);
        st = NULL;
        goto done;
    }
    {
        int rc = sql.step(st);
        if (rc == SQLITE_ROW) {
            replaced_id = (long long)sql.column_int64(st, 0);
            if (!col_blob_dup(st, 1, &replaced_layout, &replaced_len)) {
                sql.finalize(st);
                st = NULL;
                goto done;
            }
        } else if (rc != SQLITE_DONE) {
            sql.finalize(st);
            st = NULL;
            goto done;
        }
    }
    sql.finalize(st);
    st = NULL;
    st = sql_prepare("UPDATE blocks SET refs=refs+? WHERE digest=?");
    if (!st) goto done;
    for (size_t i = 0; i < unique_count; ++i) {
        int changed;
        (void)sql.reset(st);
        (void)sql.clear_bindings(st);
        if (!bind_int(st, 1, unique[i].count) || !bind_blob(st, 2, unique[i].key, 32) ||
            sql.step(st) != SQLITE_DONE) goto done;
        changed = sql.changes(g_db);
        if (!changed) {
            unsigned char *compressed = NULL;
            unsigned char *stored = NULL;
            mz_ulong bound = mz_compressBound(unique[i].len);
            mz_ulong clen = bound;
            size_t stored_len;
            sqlite3_stmt *ins;
            BOOL use_z = FALSE;
            compressed = xalloc((size_t)bound);
            if (!compressed) goto done;
            if (mz_compress2(compressed, &clen, unique[i].data, unique[i].len, 1) == MZ_OK && clen < unique[i].len)
                use_z = TRUE;
            stored_len = 1 + (use_z ? (size_t)clen : (size_t)unique[i].len);
            stored = xalloc(stored_len);
            if (!stored) {
                xfree(compressed);
                goto done;
            }
            stored[0] = use_z ? 'z' : 'r';
            memcpy(stored + 1, use_z ? compressed : unique[i].data, stored_len - 1);
            xfree(compressed);
            ins = sql_prepare("INSERT INTO blocks(digest,data,refs) VALUES(?,?,?)");
            if (!ins) {
                xfree(stored);
                goto done;
            }
            if (!bind_blob(ins, 1, unique[i].key, 32) ||
                !bind_blob(ins, 2, stored, (int)stored_len) ||
                !bind_int(ins, 3, unique[i].count) || sql.step(ins) != SQLITE_DONE) {
                sql.finalize(ins);
                xfree(stored);
                goto done;
            }
            sql.finalize(ins);
            xfree(stored);
        }
    }
    sql.finalize(st);
    st = NULL;
    if (replaced_id && !remove_point_row(replaced_id, replaced_layout, replaced_len)) goto done;
    st = sql_prepare("INSERT INTO points(slot,layout,size,digest) VALUES(?,?,?,?)");
    if (!st || !bind_i64(st, 1, slot) || !bind_blob(st, 2, layout, (int)(chunk_count * 32)) ||
        !bind_int(st, 3, (int)size) || !bind_blob(st, 4, digest, 32) || sql.step(st) != SQLITE_DONE)
        goto done;
    sql.finalize(st);
    st = NULL;
    if (!trim_store() || !txn_commit()) goto done;
    began = FALSE;
    ok = TRUE;
done:
    if (st) sql.finalize(st);
    if (began) txn_rollback();
    xfree(replaced_layout);
    xfree(chunks);
    xfree(unique);
    xfree(layout);
    return ok;
}

/* Returns 0 missing, 1 found, -1 error. */
static int get_point(uint32_t slot, unsigned char **out, uint32_t *out_len) {
    sqlite3_stmt *st = sql_prepare("SELECT layout,size,digest FROM points WHERE slot=?");
    unsigned char *layout = NULL, *digest = NULL, *result = NULL, *stored = NULL;
    int layout_len = 0, digest_len = 0, stored_len = 0;
    long long size = 0;
    size_t written = 0;
    int result_code = -1;
    mz_ulong cap = 16384;
    unsigned char *decomp = NULL;
    if (!st) return -1;
    if (!bind_i64(st, 1, slot)) {
        sql.finalize(st);
        return -1;
    }
    int rc = sql.step(st);
    if (rc == SQLITE_DONE) {
        sql.finalize(st);
        return 0;
    }
    if (rc != SQLITE_ROW) {
        sql.finalize(st);
        return -1;
    }
    size = (long long)sql.column_int64(st, 1);
    if (!col_blob_dup(st, 0, &layout, &layout_len) ||
        !col_blob_dup(st, 2, &digest, &digest_len)) {
        sql.finalize(st);
        goto done;
    }
    sql.finalize(st);
    st = NULL;
    if (layout_len <= 0 || layout_len % 32 || digest_len != 32 || size <= 0 || size > SNAPSHOT_MAX) goto done;
    result = xalloc((size_t)size);
    if (!result) goto done;
    st = sql_prepare("SELECT data FROM blocks WHERE digest=?");
    if (!st) goto done;
    for (int pos = 0; pos < layout_len; pos += 32) {
        (void)sql.reset(st);
        (void)sql.clear_bindings(st);
        if (!bind_blob(st, 1, layout + pos, 32) || sql.step(st) != SQLITE_ROW) goto done;
        xfree(stored);
        stored = NULL;
        if (!col_blob_dup(st, 0, &stored, &stored_len) || stored_len <= 0) goto done;
        if (stored[0] == 'z') {
            for (;;) {
                mz_ulong dest_len = cap;
                unsigned char *grown = xrealloc(decomp, (size_t)cap);
                if (!grown) goto done;
                decomp = grown;
                int zr = mz_uncompress(decomp, &dest_len, stored + 1, (mz_ulong)(stored_len - 1));
                if (zr == MZ_OK) {
                    if (dest_len > (size_t)size - written) goto done;
                    memcpy(result + written, decomp, (size_t)dest_len);
                    written += (size_t)dest_len;
                    break;
                }
                if (zr != MZ_BUF_ERROR || cap >= (mz_ulong)size) goto done;
                cap *= 2;
            }
        } else {
            size_t raw_len = (size_t)stored_len - 1;
            if (raw_len > (size_t)size - written) goto done;
            memcpy(result + written, stored + 1, raw_len);
            written += raw_len;
        }
    }
    if (written != (size_t)size) goto done;
    {
        unsigned char check[32];
        if (!sha256_buf(result, written, check) || memcmp(check, digest, 32) != 0) goto done;
    }
    *out = result;
    *out_len = (uint32_t)size;
    result = NULL;
    result_code = 1;
done:
    if (st) sql.finalize(st);
    xfree(layout);
    xfree(digest);
    xfree(stored);
    xfree(decomp);
    xfree(result);
    return result_code;
}

static BOOL load_history(const char *key, const unsigned char *digest, BOOL exists,
                         unsigned char **out, uint32_t *out_len) {
    sqlite3_stmt *st = NULL;
    char *save_path = NULL;
    unsigned char *rows = NULL;
    int rows_len = 0;
    BOOL found = FALSE, began = FALSE, ok = FALSE;
    unsigned char *meta = NULL;
    size_t meta_len = ROWS;
    meta = xalloc(ROWS);
    if (!meta) return FALSE;
    st = sql_prepare("SELECT path,rows FROM archive.saves WHERE digest=? ORDER BY (path=?) DESC, stamp DESC LIMIT 1");
    if (!st) goto done;
    if (!(exists ? bind_blob(st, 1, digest, 32) : bind_null(st, 1)) ||
        !bind_text(st, 2, key))
        goto done;
    int rc = sql.step(st);
    if (rc == SQLITE_ROW) {
        if (!col_text_dup(st, 0, &save_path) || !col_blob_dup(st, 1, &rows, &rows_len)) goto done;
        found = TRUE;
    } else if (rc != SQLITE_DONE) goto done;
    sql.finalize(st);
    st = NULL;
    if (found) {
        if (rows_len != ROWS) goto done;
        memcpy(meta, rows, ROWS);
        xfree(rows);
        rows = NULL;
    }
    if (!txn_begin()) goto done;
    began = TRUE;
    if (!sql_exec("DELETE FROM points; DELETE FROM main.blocks; DELETE FROM anchors;")) goto done;
    if (found) {
        sqlite3_stmt *entries = sql_prepare("SELECT tag,label,layout,size,digest FROM archive.entries WHERE path=? ORDER BY tag");
        sqlite3_stmt *ins_point = sql_prepare("INSERT INTO points(slot,layout,size,digest) VALUES(?,?,?,?)");
        sqlite3_stmt *ins_block = sql_prepare("INSERT OR IGNORE INTO main.blocks SELECT digest,data,0 FROM archive.blocks WHERE digest=?");
        sqlite3_stmt *upd_refs = sql_prepare("UPDATE main.blocks SET refs=refs+1 WHERE digest=?");
        BOOL loop_ok = entries && ins_point && ins_block && upd_refs && bind_text(entries, 1, save_path);
        if (loop_ok) rc = sql.step(entries);
        while (loop_ok && rc == SQLITE_ROW) {
            long long tag = (long long)sql.column_int64(entries, 0);
            long long size = (long long)sql.column_int64(entries, 3);
            unsigned char *label = NULL, *layout = NULL, *entry_digest = NULL;
            int label_len = 0, layout_len = 0, entry_digest_len = 0;
            loop_ok = col_blob_dup(entries, 1, &label, &label_len) &&
                      col_blob_dup(entries, 2, &layout, &layout_len) &&
                      col_blob_dup(entries, 4, &entry_digest, &entry_digest_len) &&
                      label_len == LABEL_BYTES && layout_len > 0 && layout_len % 32 == 0 &&
                      entry_digest_len == 32 && size > 0 && size <= SNAPSHOT_MAX;
            if (loop_ok) {
                (void)sql.reset(ins_point);
                (void)sql.clear_bindings(ins_point);
                loop_ok = bind_i64(ins_point, 1, tag) &&
                          bind_blob(ins_point, 2, layout, layout_len) &&
                          bind_int(ins_point, 3, (int)size) &&
                          bind_blob(ins_point, 4, entry_digest, 32) &&
                          sql.step(ins_point) == SQLITE_DONE;
            }
            for (int pos = 0; loop_ok && pos < layout_len; pos += 32) {
                (void)sql.reset(ins_block);
                (void)sql.clear_bindings(ins_block);
                loop_ok = bind_blob(ins_block, 1, layout + pos, 32) &&
                          sql.step(ins_block) == SQLITE_DONE;
                if (loop_ok) {
                    (void)sql.reset(upd_refs);
                    (void)sql.clear_bindings(upd_refs);
                    loop_ok = bind_blob(upd_refs, 1, layout + pos, 32) &&
                              sql.step(upd_refs) == SQLITE_DONE;
                }
            }
            if (loop_ok) {
                unsigned char *next = xrealloc(meta, meta_len + ENTRY_SIZE);
                if (!next) loop_ok = FALSE;
                else {
                    meta = next;
                    uint32_t t = (uint32_t)tag;
                    memcpy(meta + meta_len, &t, 4);
                    memcpy(meta + meta_len + 4, label, LABEL_BYTES);
                    meta_len += ENTRY_SIZE;
                }
            }
            xfree(label); xfree(layout); xfree(entry_digest);
            if (!loop_ok) break;
            rc = sql.step(entries);
        }
        if (loop_ok && rc != SQLITE_DONE) loop_ok = FALSE;
        if (entries) sql.finalize(entries);
        if (ins_point) sql.finalize(ins_point);
        if (ins_block) sql.finalize(ins_block);
        if (upd_refs) sql.finalize(upd_refs);
        if (!loop_ok) goto done;
    }
    if (!txn_commit()) goto done;
    began = FALSE;
    *out = meta;
    *out_len = (uint32_t)meta_len;
    meta = NULL;
    ok = TRUE;
done:
    if (st) sql.finalize(st);
    if (began) txn_rollback();
    xfree(meta);
    xfree(rows);
    xfree(save_path);
    return ok;
}

static BOOL save_history(const char *key, const unsigned char *digest, const unsigned char *meta, uint32_t meta_len) {
    sqlite3_stmt *st = NULL;
    BOOL began = FALSE, ok = FALSE;
    long long stamp = 0;
    if (meta_len < ROWS || (meta_len - ROWS) % ENTRY_SIZE) return FALSE;
    if (!txn_begin()) return FALSE;
    began = TRUE;
    if (!drop_saved(key)) goto done;
    st = sql_prepare("SELECT coalesce(max(stamp),0)+1 FROM archive.saves");
    if (!st || sql.step(st) != SQLITE_ROW) goto done;
    stamp = (long long)sql.column_int64(st, 0);
    sql.finalize(st);
    st = sql_prepare("INSERT INTO archive.saves(path,digest,rows,stamp) VALUES(?,?,?,?)");
    if (!st || !bind_text(st, 1, key) || !bind_blob(st, 2, digest, 32) ||
        !bind_blob(st, 3, meta, ROWS) || !bind_i64(st, 4, stamp) || sql.step(st) != SQLITE_DONE)
        goto done;
    sql.finalize(st);
    st = NULL;
    for (uint32_t pos = ROWS; pos + ENTRY_SIZE <= meta_len; pos += ENTRY_SIZE) {
        uint32_t tag;
        const unsigned char *label = meta + pos + 4;
        sqlite3_stmt *point = NULL, *insert_entry = NULL, *used = NULL;
        unsigned char *layout = NULL, *point_digest = NULL;
        int layout_len = 0, point_digest_len = 0;
        long long point_size = 0;
        memcpy(&tag, meta + pos, 4);
        point = sql_prepare("SELECT layout,size,digest FROM points WHERE slot=?");
        if (!point || !bind_i64(point, 1, tag)) {
            if (point) sql.finalize(point);
            goto done;
        }
        int rc = sql.step(point);
        if (rc == SQLITE_DONE) {
            sql.finalize(point);
            continue;
        }
        if (rc != SQLITE_ROW) {
            sql.finalize(point);
            goto done;
        }
        point_size = (long long)sql.column_int64(point, 1);
        if (!col_blob_dup(point, 0, &layout, &layout_len) ||
            !col_blob_dup(point, 2, &point_digest, &point_digest_len) ||
            layout_len <= 0 || layout_len % 32 || point_digest_len != 32) {
            sql.finalize(point);
            xfree(layout); xfree(point_digest);
            goto done;
        }
        sql.finalize(point);
        insert_entry = sql_prepare("INSERT INTO archive.entries(path,tag,label,layout,size,digest) VALUES(?,?,?,?,?,?)");
        used = sql_prepare("INSERT OR IGNORE INTO archive.used(path,digest) VALUES(?,?)");
        if (!insert_entry || !used ||
            !bind_text(insert_entry, 1, key) || !bind_i64(insert_entry, 2, tag) ||
            !bind_blob(insert_entry, 3, label, LABEL_BYTES) ||
            !bind_blob(insert_entry, 4, layout, layout_len) ||
            !bind_int(insert_entry, 5, (int)point_size) ||
            !bind_blob(insert_entry, 6, point_digest, 32) ||
            sql.step(insert_entry) != SQLITE_DONE) {
            if (insert_entry) sql.finalize(insert_entry);
            if (used) sql.finalize(used);
            xfree(layout); xfree(point_digest);
            goto done;
        }
        sql.finalize(insert_entry);
        for (int p = 0; p < layout_len; p += 32) {
            (void)sql.reset(used);
            (void)sql.clear_bindings(used);
            if (!bind_text(used, 1, key) || !bind_blob(used, 2, layout + p, 32) ||
                sql.step(used) != SQLITE_DONE) {
                sql.finalize(used);
                xfree(layout); xfree(point_digest);
                goto done;
            }
        }
        sql.finalize(used);
        xfree(layout);
        xfree(point_digest);
    }
    st = sql_prepare("INSERT OR IGNORE INTO archive.blocks SELECT b.digest,b.data FROM main.blocks b JOIN archive.used u ON u.digest=b.digest WHERE u.path=?");
    if (!st || !bind_text(st, 1, key) || sql.step(st) != SQLITE_DONE) goto done;
    sql.finalize(st);
    st = NULL;
    for (;;) {
        long long pages = 0, freelist = 0, page_size = 0;
        sqlite3_stmt *oldest;
        char *oldest_path = NULL;
        if (!pragma_i64("PRAGMA archive.page_count", &pages) ||
            !pragma_i64("PRAGMA archive.freelist_count", &freelist) ||
            !pragma_i64("PRAGMA archive.page_size", &page_size)) goto done;
        if ((pages - freelist) * page_size <= DISK_LIMIT) break;
        oldest = sql_prepare("SELECT path FROM archive.saves ORDER BY stamp LIMIT 1");
        if (!oldest) goto done;
        int rc = sql.step(oldest);
        if (rc == SQLITE_DONE) {
            sql.finalize(oldest);
            break;
        }
        if (rc != SQLITE_ROW || !col_text_dup(oldest, 0, &oldest_path)) {
            sql.finalize(oldest);
            xfree(oldest_path);
            goto done;
        }
        sql.finalize(oldest);
        if (!drop_saved(oldest_path)) {
            xfree(oldest_path);
            goto done;
        }
        xfree(oldest_path);
    }
    if (!txn_commit()) goto done;
    began = FALSE;
    ok = TRUE;
done:
    if (st) sql.finalize(st);
    if (began) txn_rollback();
    return ok;
}

static BOOL delete_points_after(uint32_t tag) {
    sqlite3_stmt *st = sql_prepare("SELECT id,layout FROM points WHERE slot>? ORDER BY id");
    struct Row { long long id; unsigned char *layout; int len; } *rows = NULL;
    size_t count = 0, cap = 0;
    BOOL began = FALSE, ok = FALSE;
    if (!st) return FALSE;
    if (!bind_i64(st, 1, tag)) {
        sql.finalize(st);
        return FALSE;
    }
    for (;;) {
        int rc = sql.step(st);
        if (rc == SQLITE_DONE) break;
        if (rc != SQLITE_ROW) goto done;
        if (count == cap) {
            size_t ncap = cap ? cap * 2 : 8;
            struct Row *next = xrealloc(rows, ncap * sizeof *rows);
            if (!next) goto done;
            memset(next + cap, 0, (ncap - cap) * sizeof *rows);
            rows = next;
            cap = ncap;
        }
        rows[count].id = (long long)sql.column_int64(st, 0);
        if (!col_blob_dup(st, 1, &rows[count].layout, &rows[count].len)) goto done;
        ++count;
    }
    sql.finalize(st);
    st = NULL;
    if (!txn_begin()) goto done;
    began = TRUE;
    for (size_t i = 0; i < count; ++i)
        if (!remove_point_row(rows[i].id, rows[i].layout, rows[i].len)) goto done;
    if (!txn_commit()) goto done;
    began = FALSE;
    ok = TRUE;
done:
    if (st) sql.finalize(st);
    if (began) txn_rollback();
    for (size_t i = 0; i < count; ++i) xfree(rows[i].layout);
    xfree(rows);
    return ok;
}

static BOOL drop_history(const char *key) {
    BOOL began = FALSE, ok = FALSE;
    if (!txn_begin()) return FALSE;
    began = TRUE;
    if (!drop_saved(key) || !txn_commit()) goto done;
    began = FALSE;
    ok = TRUE;
done:
    if (began) txn_rollback();
    return ok;
}

static void remember_before(const char *key, BOOL has, const unsigned char *digest) {
    BeforeRec *r = g_before;
    while (r && strcmp(r->key, key) != 0) r = r->next;
    if (!r) {
        r = xalloc(sizeof *r);
        if (!r) return;
        lstrcpynA(r->key, key, sizeof r->key);
        r->next = g_before;
        g_before = r;
    }
    r->has = has;
    if (has && digest) memcpy(r->digest, digest, 32);
}

static BOOL take_before(const char *key, BOOL *has, unsigned char digest[32]) {
    BeforeRec **pp = &g_before;
    while (*pp) {
        BeforeRec *r = *pp;
        if (strcmp(r->key, key) == 0) {
            *pp = r->next;
            *has = r->has;
            if (r->has) memcpy(digest, r->digest, 32);
            xfree(r);
            return TRUE;
        }
        pp = &r->next;
    }
    return FALSE;
}

static BOOL valid_session(const char *s) {
    if (strlen(s) != 32) return FALSE;
    for (int i = 0; i < 32; ++i) {
        char c = s[i];
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return FALSE;
    }
    return TRUE;
}

static BOOL normalize_full(const wchar_t *in, wchar_t out[MAX_PATH]) {
    DWORD n = GetFullPathNameW(in, MAX_PATH, out, NULL);
    if (!n || n >= MAX_PATH) return FALSE;
    if (n > 3 && out[n - 1] == L'\\') out[n - 1] = 0;
    return TRUE;
}

static BOOL save_path_from_raw(const char *raw, DWORD raw_len, uint32_t slot,
                               wchar_t full[MAX_PATH], char key[32]) {
    wchar_t input[MAX_PATH], parent_raw[MAX_PATH], parent[MAX_PATH];
    DWORD n;
    const wchar_t *rel;
    if (!raw_len || raw_len >= 1024 || slot >= 800) return FALSE;
    n = MultiByteToWideChar(CP_ACP, 0, raw, (int)raw_len, input, MAX_PATH);
    if (!n || n >= MAX_PATH) return FALSE;
    input[n] = 0;
    if (!normalize_full(input, full)) return FALSE;
    swprintf(parent_raw, MAX_PATH, L"%ls\\save", g_save_root);
    if (!normalize_full(parent_raw, parent)) return FALSE;
    {
        wchar_t dir[MAX_PATH];
        wchar_t *slash;
        wcscpy(dir, full);
        slash = wcsrchr(dir, L'\\');
        if (!slash) return FALSE;
        *slash = 0;
        if (_wcsicmp(dir, parent) != 0) return FALSE;
    }
    rel = full + wcslen(g_save_root);
    if (*rel != L'\\') return FALSE;
    ++rel;
    if (_wcsnicmp(rel, L"save\\", 5) != 0) return FALSE;
    rel += 5;
    {
        wchar_t expected[32];
        swprintf(expected, 32, L"s%03u.bin", slot);
        if (_wcsicmp(rel, expected) != 0) return FALSE;
    }
    snprintf(key, 32, "save\\s%03u.bin", slot);
    return TRUE;
}

static BOOL read_msg(HANDLE h, DWORD max_len, unsigned char **out, DWORD *out_len) {
    DWORD got = 0;
    unsigned char *buf = HeapAlloc(GetProcessHeap(), 0, max_len ? max_len : 1);
    if (!buf) return FALSE;
    if (!ReadFile(h, buf, max_len, &got, NULL)) {
        HeapFree(GetProcessHeap(), 0, buf);
        return FALSE;
    }
    *out = buf;
    *out_len = got;
    return TRUE;
}

static BOOL write_msg(HANDLE h, const void *data, DWORD len) {
    DWORD written = 0;
    if (!len) return TRUE;
    return WriteFile(h, data, len, &written, NULL) && written == len && FlushFileBuffers(h);
}

static BOOL parse_command(const unsigned char *buf, DWORD len, char *command, uint32_t *number) {
    char text[65];
    char c;
    unsigned long long number_value = 0;
    size_t i = 0;
    if (!len || len >= sizeof text) return FALSE;
    memcpy(text, buf, len);
    text[len] = 0;
    while (i < len && text[i] == ' ') ++i;
    if (i >= len) return FALSE;
    c = text[i++];
    if (i >= len || text[i] != ' ') return FALSE;
    ++i;
    if (i >= len || text[i] < '0' || text[i] > '9') return FALSE;
    while (i < len && text[i] >= '0' && text[i] <= '9') {
        number_value = number_value * 10 + (unsigned long long)(text[i] - '0');
        if (number_value > 0xffffffffULL) return FALSE;
        ++i;
    }
    if (i != len) return FALSE;
    *command = c;
    *number = (uint32_t)number_value;
    return TRUE;
}

static void serve_connection(HANDLE h) {
    unsigned char *cmd = NULL;
    DWORD cmd_len = 0;
    char command;
    uint32_t number;
    if (!read_msg(h, 64, &cmd, &cmd_len)) return;
    if (!parse_command(cmd, cmd_len, &command, &number)) {
        xfree(cmd);
        return;
    }
    xfree(cmd);
    if (command == 'P') {
        if (number != 0) return;
        (void)write_msg(h, g_layout, sizeof g_layout);
    } else if (command == 'D') {
        if (!number) return;
        if (!delete_points_after(number)) return;
        { char ack = 'Y'; (void)write_msg(h, &ack, 1); }
    } else if (command == 'R') {
        unsigned char *data = NULL;
        uint32_t len = 0;
        int got;
        if (!number) return;
        got = get_point(number, &data, &len);
        if (got < 0) return;
        if (got == 0) {
            uint32_t zero = 0;
            (void)write_msg(h, &zero, 4);
            return;
        }
        (void)write_msg(h, &len, 4);
        (void)write_msg(h, data, len);
        xfree(data);
    } else if (command == 'W') {
        unsigned char *snapshot = NULL;
        DWORD snapshot_len = 0;
        sqlite3_stmt *st;
        if (!number) return;
        if (!read_msg(h, SNAPSHOT_MAX, &snapshot, &snapshot_len)) return;
        if (!put_point(number, snapshot, snapshot_len)) {
            xfree(snapshot);
            return;
        }
        xfree(snapshot);
        st = sql_prepare("SELECT min(slot) FROM points");
        if (!st) return;
        uint32_t oldest = 0;
        if (sql.step(st) == SQLITE_ROW && sql.column_type(st, 0) != SQLITE_NULL)
            oldest = (uint32_t)sql.column_int64(st, 0);
        sql.finalize(st);
        (void)write_msg(h, &oldest, 4);
    } else if (command == 'B' || command == 'S' || command == 'L' || command == 'X') {
        unsigned char *raw = NULL;
        DWORD raw_len = 0;
        wchar_t full[MAX_PATH];
        char key[32];
        if (number >= 800) return;
        if (!read_msg(h, 1024, &raw, &raw_len)) return;
        BOOL path_ok = save_path_from_raw((const char *)raw, raw_len, number, full, key);
        xfree(raw);
        if (!path_ok) return;
        if (command == 'B') {
            unsigned char digest[32];
            BOOL exists = FALSE;
            if (!hash_file_w(full, digest, &exists, NULL)) return;
            remember_before(key, exists, digest);
            { char ack = 'Y'; (void)write_msg(h, &ack, 1); }
        } else if (command == 'S') {
            unsigned char *meta = NULL;
            DWORD meta_len = 0;
            unsigned char digest[32];
            BOOL exists = FALSE;
            BOOL had_before;
            unsigned char previous[32];
            if (!read_msg(h, 32 * 1024 * 1024, &meta, &meta_len)) return;
            if (meta_len < ROWS || (meta_len - ROWS) % ENTRY_SIZE) {
                xfree(meta);
                return;
            }
            if (!hash_file_w(full, digest, &exists, NULL)) {
                xfree(meta);
                return;
            }
            if (!exists) {
                xfree(meta);
                { char ack = 'Y'; (void)write_msg(h, &ack, 1); }
                return;
            }
            if (!take_before(key, &had_before, previous)) {
                xfree(meta);
                { char ack = 'Y'; (void)write_msg(h, &ack, 1); }
                return;
            }
            if (had_before && memcmp(previous, digest, 32) == 0) {
                xfree(meta);
                { char ack = 'Y'; (void)write_msg(h, &ack, 1); }
                return;
            }
            if (!save_history(key, digest, meta, meta_len)) {
                xfree(meta);
                return;
            }
            xfree(meta);
            { char ack = 'Y'; (void)write_msg(h, &ack, 1); }
        } else if (command == 'X') {
            if (GetFileAttributesW(full) == INVALID_FILE_ATTRIBUTES) {
                if (!drop_history(key)) return;
            }
            { char ack = 'Y'; (void)write_msg(h, &ack, 1); }
        } else {
            unsigned char digest[32];
            BOOL exists = FALSE;
            unsigned char *meta = NULL;
            uint32_t meta_len = 0;
            if (!hash_file_w(full, digest, &exists, NULL)) return;
            if (!load_history(key, digest, exists, &meta, &meta_len)) return;
            (void)write_msg(h, &meta_len, 4);
            (void)write_msg(h, meta, meta_len);
            xfree(meta);
        }
    }
}

static DWORD WINAPI watcher_thread(LPVOID unused) {
    HANDLE hs[2];
    (void)unused;
    hs[0] = g_host;
    hs[1] = g_cancel;
    WaitForMultipleObjects(2, hs, FALSE, INFINITE);
    InterlockedExchange(&g_stopping, 1);
    {
        HANDLE h = CreateFileW(g_pipe_name, GENERIC_READ | GENERIC_WRITE, 0, NULL, OPEN_EXISTING, 0, NULL);
        if (h != INVALID_HANDLE_VALUE) CloseHandle(h);
    }
    return 0;
}

static HANDLE create_listener(BOOL first) {
    DWORD flags = PIPE_ACCESS_DUPLEX | (first ? FILE_FLAG_FIRST_PIPE_INSTANCE : 0);
    return CreateNamedPipeW(g_pipe_name, flags,
        PIPE_TYPE_MESSAGE | PIPE_READMODE_MESSAGE | PIPE_WAIT,
        PIPE_UNLIMITED_INSTANCES, PIPE_BUF, PIPE_BUF, 0, NULL);
}

static BOOL setup_paths(const wchar_t *exe) {
    wchar_t dir[MAX_PATH];
    wchar_t docs[MAX_PATH], local[MAX_PATH], script[MAX_PATH];
    unsigned char digest[32];
    ULONGLONG script_size = 0;
    wcscpy(dir, exe);
    {
        wchar_t *p = wcsrchr(dir, L'\\');
        if (!p) return FALSE;
        *p = 0;
    }
    wcscpy(g_game, dir);
    for (int i = 0; i < 2; ++i) {
        wchar_t *p = wcsrchr(g_game, L'\\');
        if (!p) return FALSE;
        *p = 0;
    }
    swprintf(script, MAX_PATH, L"%ls\\scn.hcb", g_game);
#ifdef FVP_SERVICE_TEST
    wchar_t name[MAX_PATH];
    swprintf(name, MAX_PATH, L"%ls\\test-only.flag", g_game);
    if (GetFileAttributesW(name) != INVALID_FILE_ATTRIBUTES &&
        GetEnvironmentVariableW(L"FVP_TEST_STATE_DIR", name, MAX_PATH) > 0 &&
        GetEnvironmentVariableW(L"FVP_TEST_PROFILE_DIR", docs, MAX_PATH) > 0) {
        wcscpy(g_state_dir, name);
        if (!normalize_full(docs, g_save_root)) return FALSE;
        if (GetFileAttributesW(script) != INVALID_FILE_ATTRIBUTES) {
            if (!hash_file_w(script, digest, NULL, &script_size) ||
                script_size != 4787586ULL ||
                memcmp(digest, "\x6c\x9d\x8c\x50\xf2\xfa\x59\xdb\xfe\x91\x80\x52\x8a\xa9\xe2\x1b\xcc\xac\x16\x39\x79\xb9\x9f\x7f\x5a\x8e\x86\xf1\x87\x0f\xb9\x8e", 32) != 0)
                return FALSE;
            memcpy(g_layout, g_real_layout, sizeof g_layout);
        } else {
            memcpy(g_layout, g_test_layout, sizeof g_layout);
        }
        if (GetEnvironmentVariableW(L"FVP_TEST_BAD_LAYOUT", name, MAX_PATH) > 0)
            memset(g_layout, 0, sizeof g_layout);
        return ensure_dir(g_state_dir);
    }
#endif
    if (!hash_file_w(script, digest, NULL, &script_size) || script_size != 4787586ULL ||
        memcmp(digest, "\x6c\x9d\x8c\x50\xf2\xfa\x59\xdb\xfe\x91\x80\x52\x8a\xa9\xe2\x1b\xcc\xac\x16\x39\x79\xb9\x9f\x7f\x5a\x8e\x86\xf1\x87\x0f\xb9\x8e", 32) != 0)
        return FALSE;
    if (SHGetFolderPathW(NULL, 5, NULL, 0, docs) != S_OK ||
        SHGetFolderPathW(NULL, 0x1c, NULL, 0, local) != S_OK)
        return FALSE;
    {
        wchar_t raw[MAX_PATH];
        swprintf(raw, MAX_PATH, L"%ls\\FAVORITE\\Hoshizora no Memoria HD", docs);
        if (!normalize_full(raw, g_save_root)) return FALSE;
    }
    swprintf(g_state_dir, MAX_PATH, L"%ls\\FVP-Text-Jump\\Steam-715580\\zh-CN\\6c9d8c50", local);
    if (!ensure_dir(g_state_dir)) return FALSE;
    memcpy(g_layout, g_real_layout, sizeof g_layout);
    return TRUE;
}

int main(int argc, char **argv) {
    wchar_t exe[MAX_PATH], name[MAX_PATH];
    int parent;
    HANDLE listener, watcher;
    if (argc != 3 || !valid_session(argv[1])) return 10;
    parent = atoi(argv[2]);
    if (parent <= 0) return 11;
    if (!GetModuleFileNameW(NULL, exe, MAX_PATH)) return 12;
    if (BCryptOpenAlgorithmProvider(&g_sha, BCRYPT_SHA256_ALGORITHM, NULL, 0) != 0) return 14;
    for (unsigned i = 0; i < 256; ++i) {
        unsigned char b = (unsigned char)i, d[32];
        if (!sha256_buf(&b, 1, d)) return 14;
        g_gear[i] = (uint32_t)d[0] | ((uint32_t)d[1] << 8) |
                    ((uint32_t)d[2] << 16) | ((uint32_t)d[3] << 24);
    }
    if (!setup_paths(exe)) return 13;
    swprintf(name, MAX_PATH, L"Local\\FvpReady-%hs", argv[1]);
    g_ready = OpenEventW(EVENT_MODIFY_STATE, FALSE, name);
    swprintf(name, MAX_PATH, L"Local\\FvpCancel-%hs", argv[1]);
    g_cancel = OpenEventW(SYNCHRONIZE, FALSE, name);
    g_host = OpenProcess(SYNCHRONIZE, FALSE, (DWORD)parent);
    if (!g_ready || !g_cancel || !g_host) return 18;
    swprintf(g_pipe_name, 128, L"\\\\.\\pipe\\FvpSteam-%hs", argv[1]);
    if (!open_history(g_state_dir)) return 19;
    listener = create_listener(TRUE);
    if (listener == INVALID_HANDLE_VALUE) return 20;
    watcher = CreateThread(NULL, 0, watcher_thread, NULL, 0, NULL);
    if (!watcher) {
        CloseHandle(listener);
        return 21;
    }
    SetEvent(g_ready);
    while (!g_stopping) {
        HANDLE next;
        DWORD cpid = 0;
        BOOL connected = ConnectNamedPipe(listener, NULL);
        if (!connected && GetLastError() != ERROR_PIPE_CONNECTED) {
            CloseHandle(listener);
            if (g_stopping) break;
            listener = create_listener(FALSE);
            if (listener == INVALID_HANDLE_VALUE) break;
            continue;
        }
        if (g_stopping) {
            DisconnectNamedPipe(listener);
            CloseHandle(listener);
            break;
        }
        next = create_listener(FALSE);
        if (GetNamedPipeClientProcessId(listener, &cpid) && cpid == (DWORD)parent)
            serve_connection(listener);
        DisconnectNamedPipe(listener);
        CloseHandle(listener);
        listener = next;
        if (listener == INVALID_HANDLE_VALUE) {
            if (g_stopping) break;
            listener = create_listener(FALSE);
            if (listener == INVALID_HANDLE_VALUE) break;
        }
    }
    if (listener != INVALID_HANDLE_VALUE) CloseHandle(listener);
    if (g_db) sql.close(g_db);
    return 0;
}
