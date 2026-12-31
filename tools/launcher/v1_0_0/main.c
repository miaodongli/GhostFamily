/* SPS v1, CPython 3.11. Resolve the runtime from this executable, never
 * from PATH, the job directory or a sibling installation. No child process. */
#ifndef _WIN32
#define _GNU_SOURCE
#else
#define WIN32_LEAN_AND_MEAN
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0A00
#endif
#include <windows.h>
#endif
#include <Python.h>
#include <wchar.h>

#if PY_MAJOR_VERSION != 3 || PY_MINOR_VERSION != 11
#error "This launcher targets CPython 3.11"
#endif

#ifdef _WIN32
#define CAP 32768
#define SEP L'\\'
#define LIB L"python\\python311.dll"
#define STDLIB L"python\\Lib"
#define EXT L"python\\DLLs"
#define SITE L"python\\Lib\\site-packages"
static HMODULE library;
#define symbol(name) GetProcAddress(library, name)
#else
#include <dlfcn.h>
#include <limits.h>
#include <stdlib.h>
#ifdef __APPLE__
#include <mach-o/dyld.h>
#define LIB "python/lib/libpython3.11.dylib"
#else
#include <sys/auxv.h>
#define LIB "python/lib/libpython3.11.so.1.0"
#endif
#define CAP PATH_MAX
#define SEP L'/'
#define STDLIB L"python/lib/python3.11"
#define EXT STDLIB L"/lib-dynload"
#define SITE STDLIB L"/site-packages"
static char resolved[CAP];
static void *library;
#define symbol(name) dlsym(library, name)
#endif

static wchar_t entry[CAP], path[CAP];
static size_t base;

static int relative(const wchar_t *suffix) {
    if (base + wcslen(suffix) >= CAP) return 0;
    wmemcpy(path, entry, base);
    wcscpy(path + base, suffix);
    return 1;
}

static int locate(void) {
#ifdef _WIN32
    DWORD size = GetModuleFileNameW(NULL, entry, CAP);
    if (!size || size >= CAP || !wcsrchr(entry, SEP)) return 0;
    base = (size_t)(wcsrchr(entry, SEP) - entry + 1);
    if (!SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_SYSTEM32 | LOAD_LIBRARY_SEARCH_USER_DIRS)
        || !relative(L"python") || !AddDllDirectory(path)
        || !relative(EXT) || !AddDllDirectory(path) || !relative(LIB)) return 0;
    library = LoadLibraryExW(path, NULL, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR |
                                        LOAD_LIBRARY_SEARCH_SYSTEM32);
    return library != NULL;
#else
    char lib[CAP];
#ifdef __APPLE__
    char raw[CAP];
    uint32_t size = sizeof(raw);
    if (_NSGetExecutablePath(raw, &size) != 0) return 0;
#else
    /* The Linux SPS mount namespace has no /proc or ld.so cache. */
    const char *raw = (const char *)getauxval(AT_EXECFN);
    if (!raw) return 0;
#endif
    if (!realpath(raw, resolved) || !strrchr(resolved, '/')) return 0;
    size_t n = (size_t)(strrchr(resolved, '/') - resolved + 1);
    if (n + sizeof(LIB) > CAP) return 0;
    memcpy(lib, resolved, n);
    memcpy(lib + n, LIB, sizeof(LIB));
    library = dlopen(lib, RTLD_NOW | RTLD_GLOBAL);
    return library != NULL;
#endif
}

#define BIND(api) \
    __typeof__(&api) f_##api = (__typeof__(&api))symbol(#api); \
    if (!f_##api) return 121
#define REQUIRE(expr) do { if (f_PyStatus_Exception(expr)) goto done; } while (0)
#define SET(field, value) REQUIRE(f_PyConfig_SetString(&config, &config.field, (value)))
#define APPEND(dir) do { \
    if (!relative(dir)) goto done; \
    REQUIRE(f_PyWideStringList_Append(&config.module_search_paths, path)); \
} while (0)

static int start(void) {
    if (!locate()) return 120;
    BIND(PyPreConfig_InitIsolatedConfig);
    BIND(Py_PreInitialize);
    BIND(PyConfig_InitIsolatedConfig);
    BIND(PyConfig_SetString);
    BIND(PyWideStringList_Append);
    BIND(Py_InitializeFromConfig);
    BIND(PyStatus_Exception);
    BIND(PyConfig_Clear);
    BIND(Py_RunMain);
    PyPreConfig pre;
    f_PyPreConfig_InitIsolatedConfig(&pre);
    pre.utf8_mode = 1;
    if (f_PyStatus_Exception(f_Py_PreInitialize(&pre))) return 122;
#ifndef _WIN32
    BIND(Py_DecodeLocale);
    BIND(PyMem_RawFree);
    wchar_t *wide = f_Py_DecodeLocale(resolved, NULL);
    if (!wide || wcslen(wide) >= CAP) return 123;
    wcscpy(entry, wide);
    f_PyMem_RawFree(wide);
    base = (size_t)(wcsrchr(entry, SEP) - entry + 1);
#endif
    int result = 124;
    PyConfig config;
    f_PyConfig_InitIsolatedConfig(&config);
    config.site_import = 0;
    config.write_bytecode = 0;
    config.module_search_paths_set = 1;
    SET(program_name, entry);
    SET(executable, entry);
    SET(base_executable, entry);
    if (!relative(L"python")) goto done;
    SET(home, path);
    SET(prefix, path);
    SET(base_prefix, path);
    SET(exec_prefix, path);
    SET(base_exec_prefix, path);
    APPEND(STDLIB);
    SET(stdlib_dir, path);
    APPEND(EXT);
    APPEND(SITE);
    if (!relative(L"bootstrap.py")) goto done;
    SET(run_filename, path);
    REQUIRE(f_PyWideStringList_Append(&config.argv, path));
    REQUIRE(f_Py_InitializeFromConfig(&config));
    result = 0;
done:
    f_PyConfig_Clear(&config);
    return result ? result : f_Py_RunMain();
}

int main(int argc, char **argv) {
    (void)argv;
    if (argc != 1) return 119;
    int status = start();
    if (status) fprintf(stderr, "SPS worker exited (%d)\n", status);
    return status;
}
