#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#include <windows.h>
#include <wchar.h>

static int file_exists(const wchar_t *path) {
    DWORD attr = GetFileAttributesW(path);
    return (attr != INVALID_FILE_ATTRIBUTES) && !(attr & FILE_ATTRIBUTE_DIRECTORY);
}

static wchar_t oldPath[32768];
static wchar_t newPath[32768];
static wchar_t cmdLine[8192];

int WINAPI wWinMain(HINSTANCE hInst, HINSTANCE hPrev, LPWSTR lpCmdLine, int nShow) {
    (void)hInst; (void)hPrev; (void)nShow;

    wchar_t baseDir[MAX_PATH * 2];
    if (GetModuleFileNameW(NULL, baseDir, MAX_PATH * 2) == 0) return 1;
    wchar_t *slash = wcsrchr(baseDir, L'\\');
    if (slash) *slash = L'\0';

    wchar_t mainPy[MAX_PATH * 2];
    wcscpy(mainPy, baseDir);
    wcscat(mainPy, L"\\main.py");
    if (!file_exists(mainPy)) {
        // Fallback when exe is placed outside D:\dppro1\DesktopPet (e.g. D:\software1)
        wcscpy(baseDir, L"D:\\dppro1\\DesktopPet");
        wcscpy(mainPy, L"D:\\dppro1\\DesktopPet\\main.py");
    }
    if (!file_exists(mainPy)) {
        MessageBoxW(NULL, L"main.py not found in D:\\dppro1\\DesktopPet.", L"Deskling", MB_OK | MB_ICONERROR);
        return 1;
    }

    wchar_t pythonw[MAX_PATH * 2] = {0};
    wchar_t cand[MAX_PATH * 2];
    wcscpy(cand, baseDir);
    wcscat(cand, L"\\.venv\\Scripts\\pythonw.exe");
    if (file_exists(cand)) {
        wcscpy(pythonw, cand);
    } else if (file_exists(L"D:\\software\\ANACON\\pythonw.exe")) {
        wcscpy(pythonw, L"D:\\software\\ANACON\\pythonw.exe");
    } else if (SearchPathW(NULL, L"pythonw.exe", NULL, MAX_PATH * 2, cand, NULL) > 0) {
        wcscpy(pythonw, cand);
    } else if (SearchPathW(NULL, L"python.exe", NULL, MAX_PATH * 2, cand, NULL) > 0) {
        wcscpy(pythonw, cand);
    } else {
        MessageBoxW(NULL, L"pythonw.exe not found.", L"Deskling", MB_OK | MB_ICONERROR);
        return 2;
    }

    wchar_t pyDir[MAX_PATH * 2];
    wcscpy(pyDir, pythonw);
    wchar_t *pySlash = wcsrchr(pyDir, L'\\');
    if (pySlash) *pySlash = L'\0';

    oldPath[0] = L'\0';
    GetEnvironmentVariableW(L"PATH", oldPath, 32768);
    wcscpy(newPath, pyDir);
    wcscat(newPath, L";");
    wcscat(newPath, pyDir);
    wcscat(newPath, L"\\Library\\bin;");
    wcscat(newPath, pyDir);
    wcscat(newPath, L"\\Scripts;");
    wcscat(newPath, pyDir);
    wcscat(newPath, L"\\DLLs;");
    wcscat(newPath, oldPath);
    SetEnvironmentVariableW(L"PATH", newPath);
    SetEnvironmentVariableW(L"QTWEBENGINE_DISABLE_SANDBOX", L"1");
    SetEnvironmentVariableW(
        L"QTWEBENGINE_CHROMIUM_FLAGS",
        L"--no-sandbox --no-proxy-server --enable-webgl --ignore-gpu-blocklist"
    );

    wcscpy(cmdLine, L"\"");
    wcscat(cmdLine, pythonw);
    wcscat(cmdLine, L"\" \"");
    wcscat(cmdLine, mainPy);
    wcscat(cmdLine, L"\"");
    if (lpCmdLine && lpCmdLine[0] != L'\0') {
        wcscat(cmdLine, L" ");
        wcscat(cmdLine, lpCmdLine);
    }

    STARTUPINFOW si;
    PROCESS_INFORMATION pi;
    ZeroMemory(&si, sizeof(si));
    si.cb = sizeof(si);
    ZeroMemory(&pi, sizeof(pi));

    if (!CreateProcessW(
            pythonw,
            cmdLine,
            NULL,
            NULL,
            FALSE,
            CREATE_NO_WINDOW | DETACHED_PROCESS,
            NULL,
            baseDir,
            &si,
            &pi)) {
        return 3;
    }

    CloseHandle(pi.hProcess);
    CloseHandle(pi.hThread);
    return 0;
}
