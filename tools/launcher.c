#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#include <windows.h>
#include <wchar.h>

#define PATH_CAP (MAX_PATH * 2)
#define ENV_CAP 32768
#define CMD_CAP 8192

static int file_exists(const wchar_t *path) {
    DWORD attr = GetFileAttributesW(path);
    return (attr != INVALID_FILE_ATTRIBUTES) && !(attr & FILE_ATTRIBUTE_DIRECTORY);
}

static int buf_copy(wchar_t *dst, size_t cap, const wchar_t *src) {
    if (!dst || !src || cap == 0) return 0;
    size_t len = wcsnlen(src, cap);
    if (len >= cap) return 0;
    wmemcpy(dst, src, len + 1);
    return 1;
}

static int buf_append(wchar_t *dst, size_t cap, const wchar_t *src) {
    if (!dst || !src || cap == 0) return 0;
    size_t cur = wcsnlen(dst, cap);
    if (cur >= cap) return 0;
    size_t add = wcsnlen(src, cap - cur);
    if (cur + add >= cap) return 0;
    wmemcpy(dst + cur, src, add + 1);
    return 1;
}

static int resolve_base_dir(wchar_t *baseDir, size_t cap, wchar_t *mainPy, size_t mainCap) {
    DWORD got = GetModuleFileNameW(NULL, baseDir, (DWORD)cap);
    if (got == 0 || got >= cap) return 0;
    wchar_t *slash = wcsrchr(baseDir, L'\\');
    if (slash) *slash = L'\0';

    if (buf_copy(mainPy, mainCap, baseDir) && buf_append(mainPy, mainCap, L"\\main.py") && file_exists(mainPy)) {
        return 1;
    }

    // Check parent directory (e.g. when launcher.exe is built inside tools/ or dist/)
    wchar_t parentDir[PATH_CAP];
    if (buf_copy(parentDir, PATH_CAP, baseDir)) {
        wchar_t *parentSlash = wcsrchr(parentDir, L'\\');
        if (parentSlash) {
            *parentSlash = L'\0';
            if (buf_copy(mainPy, mainCap, parentDir) && buf_append(mainPy, mainCap, L"\\main.py") && file_exists(mainPy)) {
                return buf_copy(baseDir, cap, parentDir);
            }
        }
    }

    // Optional explicit environment override: DESKLING_HOME
    wchar_t envHome[PATH_CAP];
    DWORD envLen = GetEnvironmentVariableW(L"DESKLING_HOME", envHome, PATH_CAP);
    if (envLen > 0 && envLen < PATH_CAP) {
        if (buf_copy(mainPy, mainCap, envHome) && buf_append(mainPy, mainCap, L"\\main.py") && file_exists(mainPy)) {
            return buf_copy(baseDir, cap, envHome);
        }
    }
    return 0;
}

static wchar_t oldPath[ENV_CAP];
static wchar_t newPath[ENV_CAP];
static wchar_t cmdLine[CMD_CAP];

int WINAPI wWinMain(HINSTANCE hInst, HINSTANCE hPrev, LPWSTR lpCmdLine, int nShow) {
    (void)hInst; (void)hPrev; (void)nShow;

    wchar_t baseDir[PATH_CAP];
    wchar_t mainPy[PATH_CAP];
    if (!resolve_base_dir(baseDir, PATH_CAP, mainPy, PATH_CAP)) {
        MessageBoxW(
            NULL,
            L"main.py not found next to launcher. Place the launcher in the Deskling folder or set DESKLING_HOME.",
            L"Deskling",
            MB_OK | MB_ICONERROR
        );
        return 1;
    }

    wchar_t pythonw[PATH_CAP] = {0};
    wchar_t cand[PATH_CAP];
    if (buf_copy(cand, PATH_CAP, baseDir)
        && buf_append(cand, PATH_CAP, L"\\.venv\\Scripts\\pythonw.exe")
        && file_exists(cand)) {
        buf_copy(pythonw, PATH_CAP, cand);
    } else if (SearchPathW(NULL, L"pythonw.exe", NULL, PATH_CAP, cand, NULL) > 0) {
        buf_copy(pythonw, PATH_CAP, cand);
    } else if (SearchPathW(NULL, L"pyw.exe", NULL, PATH_CAP, cand, NULL) > 0) {
        buf_copy(pythonw, PATH_CAP, cand);
    } else if (SearchPathW(NULL, L"python.exe", NULL, PATH_CAP, cand, NULL) > 0) {
        buf_copy(pythonw, PATH_CAP, cand);
    } else {
        MessageBoxW(NULL, L"pythonw.exe / python.exe not found on PATH.", L"Deskling", MB_OK | MB_ICONERROR);
        return 2;
    }

    wchar_t pyDir[PATH_CAP];
    if (!buf_copy(pyDir, PATH_CAP, pythonw)) return 2;
    wchar_t *pySlash = wcsrchr(pyDir, L'\\');
    if (pySlash) *pySlash = L'\0';

    oldPath[0] = L'\0';
    GetEnvironmentVariableW(L"PATH", oldPath, ENV_CAP);
    newPath[0] = L'\0';
    buf_append(newPath, ENV_CAP, pyDir);
    buf_append(newPath, ENV_CAP, L";");
    buf_append(newPath, ENV_CAP, pyDir);
    buf_append(newPath, ENV_CAP, L"\\Library\\bin;");
    buf_append(newPath, ENV_CAP, pyDir);
    buf_append(newPath, ENV_CAP, L"\\Scripts;");
    buf_append(newPath, ENV_CAP, pyDir);
    buf_append(newPath, ENV_CAP, L"\\DLLs;");
    buf_append(newPath, ENV_CAP, oldPath);
    SetEnvironmentVariableW(L"PATH", newPath);
    SetEnvironmentVariableW(L"QTWEBENGINE_DISABLE_SANDBOX", L"1");
    SetEnvironmentVariableW(
        L"QTWEBENGINE_CHROMIUM_FLAGS",
        L"--no-sandbox --no-proxy-server --enable-webgl --ignore-gpu-blocklist"
    );

    cmdLine[0] = L'\0';
    if (!buf_append(cmdLine, CMD_CAP, L"\"")
        || !buf_append(cmdLine, CMD_CAP, pythonw)
        || !buf_append(cmdLine, CMD_CAP, L"\" \"")
        || !buf_append(cmdLine, CMD_CAP, mainPy)
        || !buf_append(cmdLine, CMD_CAP, L"\"")) {
        MessageBoxW(NULL, L"Command line exceeds maximum length.", L"Deskling", MB_OK | MB_ICONERROR);
        return 3;
    }
    if (lpCmdLine && lpCmdLine[0] != L'\0') {
        if (!buf_append(cmdLine, CMD_CAP, L" ") || !buf_append(cmdLine, CMD_CAP, lpCmdLine)) {
            MessageBoxW(NULL, L"Command line arguments exceed maximum length.", L"Deskling", MB_OK | MB_ICONERROR);
            return 3;
        }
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
