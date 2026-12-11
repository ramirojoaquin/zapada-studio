/*
 * Zapada Studio launcher: starts the embedded Python with `python -m zapada app` inside this process, so the window
 * belongs to a program called "Zapada Studio" (Dock, taskbar and desktop show its name and icon) while sys.executable
 * is the real embedded Python that the engine subprocesses run with.
 *
 * Layout next to the launcher (BUNDLE_RELATIVE_ROOT moves it, "../Resources" inside a macOS .app):
 *   python/   python-build-standalone with the base packages in its site-packages
 *   app/      the source code (src, engines, assets, pyproject.toml)
 *
 * Windows links with /DELAYLOAD:python312.dll delayimp.lib so the DLL is found in python\ after SetDllDirectoryW.
 *
 * `launcher --cli <command> [arguments]` runs `python -m zapada <command> ...` instead of the app (self-test, the
 * one-line installers). Any other arguments go to `zapada app`.
 */
#define PY_SSIZE_T_CLEAN
#include <Python.h>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef BUNDLE_RELATIVE_ROOT
#define BUNDLE_RELATIVE_ROOT "."
#endif

#ifdef _WIN32
#include <windows.h>
#define PATH_SIZE 32768
typedef wchar_t native_char;
/* Two steps, so a macro argument such as BUNDLE_RELATIVE_ROOT expands before the L is pasted. */
#define NATIVE_LITERAL(text) L##text
#define NATIVE(text) NATIVE_LITERAL(text)
#define SEPARATOR L"\\"
#else
#include <limits.h>
#include <unistd.h>
#ifdef __APPLE__
#include <mach-o/dyld.h>
#endif
#define PATH_SIZE PATH_MAX
typedef char native_char;
#define NATIVE(text) text
#define SEPARATOR "/"
#endif

static void fail(const char *what, PyStatus status) {
#ifdef _WIN32
    wchar_t message[1024];
    swprintf(message, 1024, L"Zapada Studio could not start: %hs (%hs)", what, status.err_msg ? status.err_msg : "");
    MessageBoxW(NULL, message, L"Zapada Studio", MB_ICONERROR);
#else
    fprintf(stderr, "Zapada Studio could not start: %s (%s)\n", what, status.err_msg ? status.err_msg : "");
#endif
    if (PyStatus_Exception(status)) {
        Py_ExitStatusException(status);
    }
    exit(1);
}

/* The folder of this executable, with symbolic links resolved (an AppImage runs it from its mount point). */
static int find_own_folder(native_char *folder) {
#ifdef _WIN32
    DWORD length = GetModuleFileNameW(NULL, folder, PATH_SIZE);
    if (length == 0 || length >= PATH_SIZE) return 0;
    wchar_t *last = wcsrchr(folder, L'\\');
#else
    char path[PATH_SIZE];
#ifdef __APPLE__
    uint32_t size = sizeof(path);
    if (_NSGetExecutablePath(path, &size) != 0) return 0;
#else
    ssize_t length = readlink("/proc/self/exe", path, sizeof(path) - 1);
    if (length <= 0) return 0;
    path[length] = '\0';
#endif
    if (realpath(path, folder) == NULL) return 0;
    char *last = strrchr(folder, '/');
#endif
    if (last == NULL) return 0;
    *last = 0;
    return 1;
}

static void join(native_char *target, const native_char *first, const native_char *second) {
#ifdef _WIN32
    swprintf(target, PATH_SIZE, L"%ls\\%ls", first, second);
#else
    snprintf(target, PATH_SIZE, "%s/%s", first, second);
#endif
}

#ifdef _WIN32
int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR command_line, int show) {
    int argc = __argc;
    wchar_t **argv = __wargv;
#else
int main(int argc, char **argv) {
#endif
    static native_char own_folder[PATH_SIZE], root[PATH_SIZE], home[PATH_SIZE], executable[PATH_SIZE];
    if (!find_own_folder(own_folder)) {
        fail("cannot find the launcher folder", PyStatus_Error("readlink"));
    }
    join(root, own_folder, NATIVE(BUNDLE_RELATIVE_ROOT));
#ifdef _WIN32
    wchar_t resolved[PATH_SIZE];
    if (GetFullPathNameW(root, PATH_SIZE, resolved, NULL)) wcscpy(root, resolved);
    SetEnvironmentVariableW(L"ZAPADA_BUNDLE_DIR", root);
    _wputenv_s(L"ZAPADA_BUNDLE_DIR", root);
    join(home, root, L"python");
    join(executable, home, L"pythonw.exe");
    /* python312.dll is delay-loaded (/DELAYLOAD) from the python folder, which is not next to the launcher. */
    SetDllDirectoryW(home);
#else
    char resolved[PATH_SIZE];
    if (realpath(root, resolved) != NULL) strcpy(root, resolved);
    setenv("ZAPADA_BUNDLE_DIR", root, 1);
    join(home, root, "python");
    join(executable, home, "bin/python3");
#endif

    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.site_import = 1;
    config.user_site_directory = 0;
    PyStatus status;
#ifdef _WIN32
    status = PyConfig_SetString(&config, &config.home, home);
    if (!PyStatus_Exception(status)) status = PyConfig_SetString(&config, &config.executable, executable);
    if (!PyStatus_Exception(status)) status = PyConfig_SetString(&config, &config.program_name, L"Zapada Studio");
    if (!PyStatus_Exception(status)) status = PyConfig_SetString(&config, &config.run_module, L"zapada");
#else
    status = PyConfig_SetBytesString(&config, &config.home, home);
    if (!PyStatus_Exception(status)) status = PyConfig_SetBytesString(&config, &config.executable, executable);
    if (!PyStatus_Exception(status)) status = PyConfig_SetBytesString(&config, &config.program_name, "zapada-studio");
    if (!PyStatus_Exception(status)) status = PyConfig_SetString(&config, &config.run_module, L"zapada");
#endif
    if (PyStatus_Exception(status)) {
        PyConfig_Clear(&config);
        fail("cannot configure Python", status);
    }

    /* argv for `python -m zapada`: argv[0], then `app` and the arguments, or what follows --cli. */
    int is_cli = argc > 1 && (
#ifdef _WIN32
        wcscmp(argv[1], L"--cli") == 0
#else
        strcmp(argv[1], "--cli") == 0
#endif
    );
    int count = is_cli ? argc - 1 : argc + 1;
    native_char **arguments = calloc((size_t)count, sizeof(native_char *));
    arguments[0] = argv[0];
    if (is_cli) {
        for (int index = 2; index < argc; index++) arguments[index - 1] = argv[index];
    } else {
        arguments[1] = NATIVE("app");
        for (int index = 1; index < argc; index++) arguments[index + 1] = argv[index];
    }
#ifdef _WIN32
    status = PyConfig_SetArgv(&config, count, arguments);
#else
    status = PyConfig_SetBytesArgv(&config, count, arguments);
#endif
    free(arguments);
    if (PyStatus_Exception(status)) {
        PyConfig_Clear(&config);
        fail("cannot pass the arguments", status);
    }
    status = Py_InitializeFromConfig(&config);
    PyConfig_Clear(&config);
    if (PyStatus_Exception(status)) {
        fail("cannot start Python", status);
    }
    return Py_RunMain();
}
