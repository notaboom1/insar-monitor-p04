/* Native Unicode launcher for the private, isolated CPython distribution.
 * No shell, PATH search, environment installation, or runtime download is used.
 */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shlobj.h>
#include <knownfolders.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>

#define PATH_CAPACITY 32768

static void error_box(const wchar_t *message, DWORD error) {
    wchar_t system[1024] = L"";
    wchar_t display[4096];
    FormatMessageW(FORMAT_MESSAGE_FROM_SYSTEM | FORMAT_MESSAGE_IGNORE_INSERTS,
                   NULL, error, 0, system, 1024, NULL);
    _snwprintf_s(display, 4096, _TRUNCATE,
                 L"%ls\n\nWindows error %lu: %ls", message, error, system);
    MessageBoxW(NULL, display, L"InSAR Monitor Desktop", MB_OK | MB_ICONERROR);
}

static int join_path(wchar_t *destination, const wchar_t *base, const wchar_t *suffix) {
    if (wcslen(base) + wcslen(suffix) + 2 >= PATH_CAPACITY) return 0;
    return _snwprintf_s(destination, PATH_CAPACITY, _TRUNCATE, L"%ls\\%ls", base, suffix) >= 0;
}

static int ensure_directory(const wchar_t *path) {
    if (CreateDirectoryW(path, NULL)) return 1;
    if (GetLastError() != ERROR_ALREADY_EXISTS) return 0;
    DWORD attributes = GetFileAttributesW(path);
    return attributes != INVALID_FILE_ATTRIBUTES && (attributes & FILE_ATTRIBUTE_DIRECTORY);
}

static void write_utf8(HANDLE file, const wchar_t *text) {
    int count = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, text, -1, NULL, 0, NULL, NULL);
    if (count <= 1) return;
    char *encoded = (char *)malloc((size_t)count);
    if (encoded == NULL) return;
    if (WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, text, -1, encoded, count, NULL, NULL)) {
        DWORD written;
        WriteFile(file, encoded, (DWORD)(count - 1), &written, NULL);
    }
    free(encoded);
}

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR arguments, int show) {
    (void)instance; (void)previous; (void)show;
    wchar_t *directory = (wchar_t *)calloc(PATH_CAPACITY, sizeof(wchar_t));
    wchar_t *python = (wchar_t *)calloc(PATH_CAPACITY, sizeof(wchar_t));
    wchar_t *logs = (wchar_t *)calloc(PATH_CAPACITY, sizeof(wchar_t));
    wchar_t *log_path = (wchar_t *)calloc(PATH_CAPACITY, sizeof(wchar_t));
    wchar_t *command = (wchar_t *)calloc(PATH_CAPACITY, sizeof(wchar_t));
    if (!directory || !python || !logs || !log_path || !command) {
        error_box(L"There is not enough memory to start the application.", ERROR_OUTOFMEMORY);
        return 1;
    }
    DWORD length = GetModuleFileNameW(NULL, directory, PATH_CAPACITY);
    wchar_t *separator = length && length < PATH_CAPACITY ? wcsrchr(directory, L'\\') : NULL;
    if (separator == NULL) {
        error_box(L"Cannot determine the installed application directory.", GetLastError());
        return 1;
    }
    *separator = L'\0';
    if (!join_path(python, directory, L"python\\pythonw.exe")
            || GetFileAttributesW(python) == INVALID_FILE_ATTRIBUTES) {
        error_box(L"The private Python runtime is missing. Extract the entire portable ZIP or reinstall the application.", ERROR_FILE_NOT_FOUND);
        return 1;
    }
    PWSTR local_app_data = NULL;
    HRESULT folder = SHGetKnownFolderPath(&FOLDERID_LocalAppData, KF_FLAG_CREATE, NULL, &local_app_data);
    if (FAILED(folder) || !local_app_data) {
        error_box(L"Cannot find the local application-data directory.", (DWORD)folder);
        return 1;
    }
    if (!join_path(logs, local_app_data, L"InSARMonitorDesktop") || !ensure_directory(logs)) {
        error_box(L"Cannot create the application's local data directory.", GetLastError());
        CoTaskMemFree(local_app_data);
        return 1;
    }
    CoTaskMemFree(local_app_data);
    if (!join_path(log_path, logs, L"logs") || !ensure_directory(log_path)) {
        error_box(L"Cannot create the application log directory.", GetLastError());
        return 1;
    }
    wcscpy_s(logs, PATH_CAPACITY, log_path);
    SYSTEMTIME now;
    GetLocalTime(&now);
    wchar_t log_name[128];
    _snwprintf_s(log_name, 128, _TRUNCATE,
        L"desktop-%04u%02u%02u-%02u%02u%02u-%lu.log", now.wYear, now.wMonth,
        now.wDay, now.wHour, now.wMinute, now.wSecond, GetCurrentProcessId());
    if (!join_path(log_path, logs, log_name)) {
        error_box(L"The application log path is too long.", ERROR_FILENAME_EXCED_RANGE);
        return 1;
    }
    SECURITY_ATTRIBUTES security = {sizeof(SECURITY_ATTRIBUTES), NULL, TRUE};
    HANDLE log = CreateFileW(log_path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE,
                            &security, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
    HANDLE input = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                              &security, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (log == INVALID_HANDLE_VALUE || input == INVALID_HANDLE_VALUE) {
        error_box(L"Cannot open the application log or standard input.", GetLastError());
        return 1;
    }
    write_utf8(log, L"InSAR Monitor Desktop launcher\r\nPrivate runtime: ");
    write_utf8(log, python);
    write_utf8(log, L"\r\n");
    /* _pth already isolates imports. Also remove inherited Python overrides. */
    SetEnvironmentVariableW(L"PYTHONHOME", NULL);
    SetEnvironmentVariableW(L"PYTHONPATH", NULL);
    SetEnvironmentVariableW(L"INSAR_MONITOR_DESKTOP_LOG", log_path);
    /* Preserve Windows' original quoted argument tail after the fixed module.
     * These are application arguments, never interpreter options or a shell.
     * This supports --no-browser and Unicode --connection-file paths in CI.
     */
    if (_snwprintf_s(command, PATH_CAPACITY, _TRUNCATE,
            L"\"%ls\" -I -B -u -X utf8 -m insar_monitor.desktop %ls", python,
            arguments ? arguments : L"") < 0) {
        error_box(L"The runtime command is too long.", ERROR_FILENAME_EXCED_RANGE);
        return 1;
    }
    STARTUPINFOEXW startup;
    PROCESS_INFORMATION process;
    ZeroMemory(&startup, sizeof(startup));
    ZeroMemory(&process, sizeof(process));
    startup.StartupInfo.cb = sizeof(startup);
    startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    startup.StartupInfo.hStdInput = input;
    startup.StartupInfo.hStdOutput = log;
    startup.StartupInfo.hStdError = log;
    SIZE_T attribute_bytes = 0;
    InitializeProcThreadAttributeList(NULL, 1, 0, &attribute_bytes);
    startup.lpAttributeList = (LPPROC_THREAD_ATTRIBUTE_LIST)malloc(attribute_bytes);
    HANDLE handles[] = {input, log};
    if (!startup.lpAttributeList
            || !InitializeProcThreadAttributeList(startup.lpAttributeList, 1, 0, &attribute_bytes)
            || !UpdateProcThreadAttribute(startup.lpAttributeList, 0,
                PROC_THREAD_ATTRIBUTE_HANDLE_LIST, handles, sizeof(handles), NULL, NULL)) {
        error_box(L"Cannot prepare the isolated application process.", GetLastError());
        return 1;
    }
    BOOL created = CreateProcessW(python, command, NULL, NULL, TRUE,
        EXTENDED_STARTUPINFO_PRESENT | CREATE_NO_WINDOW, NULL, directory,
        &startup.StartupInfo, &process);
    DWORD launch_error = GetLastError();
    DeleteProcThreadAttributeList(startup.lpAttributeList);
    free(startup.lpAttributeList);
    CloseHandle(input);
    if (!created) {
        write_utf8(log, L"CreateProcessW failed.\r\n");
        CloseHandle(log);
        error_box(L"Cannot start the private Python runtime. See the logs in LocalAppData\\InSARMonitorDesktop\\logs.", launch_error);
        return 1;
    }
    CloseHandle(process.hThread);
    WaitForSingleObject(process.hProcess, INFINITE);
    DWORD exit_code = 1;
    GetExitCodeProcess(process.hProcess, &exit_code);
    CloseHandle(process.hProcess);
    wchar_t end[128];
    _snwprintf_s(end, 128, _TRUNCATE, L"\r\nApplication exit code: %lu\r\n", exit_code);
    write_utf8(log, end);
    CloseHandle(log);
    if (exit_code != 0) {
        wchar_t message[4096];
        _snwprintf_s(message, 4096, _TRUNCATE,
            L"The application stopped with exit code %lu.\n\nDiagnostic log:\n%ls", exit_code, log_path);
        MessageBoxW(NULL, message, L"InSAR Monitor Desktop", MB_OK | MB_ICONERROR);
    }
    free(directory); free(python); free(logs); free(log_path); free(command);
    return (int)exit_code;
}
