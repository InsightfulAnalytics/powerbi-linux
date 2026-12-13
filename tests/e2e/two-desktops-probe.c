/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Browser frames reach the hosts of two Desktops open at the same time.
 *
 * Three processes of one prefix play the parts of a real session:
 *   - the first "Desktop" (this process) starts the runtime's frame receiver and
 *     shows a main window with one browser-like host (class Chrome_WidgetWin_0);
 *   - a second "Desktop" (this program with "second") does the same, with its
 *     window at the same desktop coordinates, as Wine sees two Desktop windows
 *     that a Wayland compositor shows side by side;
 *   - a "GPU process" (this program with "publish"), started by the first
 *     Desktop after the second, so it inherits the first one's environment as
 *     WebView2's shared GPU process does. It resolves each host the way DXVK
 *     does at every Present and publishes a solid colour for it.
 * Checks:
 *   1. the GPU process resolves the first Desktop's host;
 *   2. it resolves the second Desktop's host;
 *   3. the first host shows its frame with the second window over it;
 *   4. the second host shows its frame.
 * Before the correction, 2 failed (only the first Desktop was an owner), so 4
 * failed with it, and 3 failed (the second window counted as covering). */
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>

#define WIDTH 480
#define HEIGHT 360
#define OWNER_CLASS L"PowerBITwoDesktopsOwner"
#define HOST_CLASS L"Chrome_WidgetWin_0"
#define SECOND_TITLE L"Power BI two Desktops probe (second) - disposable"
#define FIRST_BGRA 0x00ff0000
#define SECOND_BGRA 0x0000ff00

typedef BOOL (CDECL *start_consumer_fn)(void);
typedef BOOL (CDECL *publish_fn)(HWND, HWND, const void *, UINT, UINT, UINT);
typedef HWND (CDECL *resolve_fn)(HWND);

static start_consumer_fn start_consumer;
static publish_fn publish;
static resolve_fn resolve;

static LRESULT CALLBACK host_proc(HWND window, UINT message, WPARAM wparam, LPARAM lparam)
{
    PAINTSTRUCT paint;
    switch (message)
    {
    case WM_ERASEBKGND:
        return 1;
    case WM_PAINT:
        /* The receiver paints the host; the probe never does. */
        BeginPaint(window, &paint);
        EndPaint(window, &paint);
        return 0;
    }
    return DefWindowProcW(window, message, wparam, lparam);
}

static void pump(DWORD milliseconds)
{
    DWORD end = GetTickCount() + milliseconds;
    MSG message;
    while ((LONG)(end - GetTickCount()) > 0)
    {
        while (PeekMessageW(&message, NULL, 0, 0, PM_REMOVE))
        {
            TranslateMessage(&message);
            DispatchMessageW(&message);
        }
        Sleep(10);
    }
}

/* Read the host's lower right until it shows the colour or the time is up. */
static BOOL shows(HWND host, COLORREF expected, DWORD milliseconds, COLORREF *seen)
{
    RECT client;
    DWORD end = GetTickCount() + milliseconds;
    HDC dc;
    GetClientRect(host, &client);
    do
    {
        dc = GetDC(host);
        *seen = GetPixel(dc, client.right * 5 / 6, client.bottom * 5 / 6);
        ReleaseDC(host, dc);
        if (*seen == expected) return TRUE;
        pump(50);
    } while ((LONG)(end - GetTickCount()) > 0);
    return FALSE;
}

static BOOL load(void)
{
    HMODULE dcomp = LoadLibraryW(L"dcomp.dll");
    start_consumer = dcomp ? (start_consumer_fn)GetProcAddress(dcomp, "pbi_dcomp_start_consumer") : NULL;
    publish = dcomp ? (publish_fn)GetProcAddress(dcomp, "pbi_dcomp_publish") : NULL;
    resolve = dcomp ? (resolve_fn)GetProcAddress(dcomp, "pbi_dcomp_resolve_host") : NULL;
    return start_consumer && publish && resolve;
}

/* A Desktop: receiver, main window at (100,100) and its host. */
static HWND desktop(const WCHAR *title, HWND *host)
{
    WNDCLASSW owner_class = {0}, host_class = {0};
    HINSTANCE instance = GetModuleHandleW(NULL);
    HWND owner;
    RECT client;
    owner_class.lpfnWndProc = DefWindowProcW;
    owner_class.hInstance = instance;
    owner_class.hbrBackground = GetStockObject(WHITE_BRUSH);
    owner_class.lpszClassName = OWNER_CLASS;
    host_class.lpfnWndProc = host_proc;
    host_class.hInstance = instance;
    host_class.lpszClassName = HOST_CLASS;
    if (!start_consumer() || !RegisterClassW(&owner_class) || !RegisterClassW(&host_class)) return NULL;
    owner = CreateWindowExW(0, OWNER_CLASS, title, WS_OVERLAPPED | WS_CAPTION | WS_CLIPCHILDREN | WS_VISIBLE,
                            100, 100, WIDTH + 64, HEIGHT + 96, NULL, NULL, instance, NULL);
    if (!owner) return NULL;
    GetClientRect(owner, &client);
    *host = CreateWindowExW(0, HOST_CLASS, L"", WS_CHILD | WS_VISIBLE | WS_CLIPSIBLINGS,
                            0, 0, client.right, client.bottom, owner, NULL, instance, NULL);
    return *host ? owner : NULL;
}

static HANDLE spawn(const WCHAR *arguments)
{
    WCHAR path[MAX_PATH], command[MAX_PATH + 96];
    STARTUPINFOW startup = {sizeof(startup)};
    PROCESS_INFORMATION process;
    GetModuleFileNameW(NULL, path, MAX_PATH);
    swprintf(command, MAX_PATH + 96, L"\"%ls\" %ls", path, arguments);
    if (!CreateProcessW(path, command, NULL, NULL, FALSE, 0, NULL, NULL, &startup, &process)) return NULL;
    CloseHandle(process.hThread);
    return process.hProcess;
}

/* Wait for a process while this one keeps pumping its own windows. */
static DWORD finish(HANDLE process, DWORD milliseconds)
{
    DWORD end = GetTickCount() + milliseconds, code = 255;
    while (WaitForSingleObject(process, 0) == WAIT_TIMEOUT && (LONG)(end - GetTickCount()) > 0) pump(50);
    if (WaitForSingleObject(process, 0) == WAIT_TIMEOUT) TerminateProcess(process, 254);
    GetExitCodeProcess(process, &code);
    CloseHandle(process);
    return code;
}

/* The second Desktop: exit 0 when its host showed its frame. */
static int second(void)
{
    HWND owner, host;
    COLORREF seen;
    if (!(owner = desktop(SECOND_TITLE, &host))) return 3;
    pump(300);
    return shows(host, RGB(0, 255, 0), 20000, &seen) ? 0 : 2;
}

/* The GPU process: bit 0/1 set when the first/second host did not resolve,
 * bit 2/3 when its frame was not published. It stays until the Desktops have
 * checked their hosts, as the real one does: the frames live in its mappings. */
static int publisher(HWND first, HWND second_host)
{
    HWND hosts[2] = {first, second_host}, target;
    DWORD colours[2] = {FIRST_BGRA, SECOND_BGRA};
    DWORD *pixels = malloc(WIDTH * HEIGHT * 4);
    int i, j, result = 0;
    if (!pixels) return 15;
    for (i = 0; i < 2; i++)
    {
        if (!(target = resolve(hosts[i]))) { result |= 1 << i; continue; }
        for (j = 0; j < WIDTH * HEIGHT; j++) pixels[j] = colours[i];
        if (!publish(target, hosts[i], pixels, WIDTH, HEIGHT, WIDTH * 4)) result |= 4 << i;
    }
    free(pixels);
    Sleep(12000);
    return result;
}

static int passed, failed;

static void check(const char *name, BOOL ok, const char *detail)
{
    if (ok) { printf("PASS %s\n", name); passed++; }
    else { printf("FAIL %s: %s\n", name, detail); failed++; }
}

int wmain(int argc, WCHAR **argv)
{
    HWND owner, host, other = NULL, other_host = NULL;
    HANDLE second_process, gpu;
    WCHAR arguments[64];
    DWORD second_code, gpu_code, end;
    COLORREF seen;
    BOOL ok;
    char detail[96];

    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    if (!load())
    {
        printf("FAIL setup: this runtime's dcomp.dll has no frame receiver\nRESULT passed=0 failed=1\n");
        return 1;
    }
    if (argc == 2 && !wcscmp(argv[1], L"second")) return second();
    if (argc == 4 && !wcscmp(argv[1], L"publish"))
        return publisher((HWND)(ULONG_PTR)wcstoull(argv[2], NULL, 16),
                         (HWND)(ULONG_PTR)wcstoull(argv[3], NULL, 16));

    if (!(owner = desktop(L"Power BI two Desktops probe (first) - disposable", &host)))
    {
        printf("FAIL setup: first window or receiver\nRESULT passed=0 failed=1\n");
        return 1;
    }
    pump(500);
    if (!(second_process = spawn(L"second")))
    {
        printf("FAIL setup: second process\nRESULT passed=0 failed=1\n");
        return 1;
    }
    for (end = GetTickCount() + 15000; !other_host && (LONG)(end - GetTickCount()) > 0; pump(100))
        if ((other = FindWindowW(OWNER_CLASS, SECOND_TITLE)))
            other_host = FindWindowExW(other, NULL, HOST_CLASS, NULL);
    if (!other_host)
    {
        printf("FAIL setup: second window never appeared (exit %lu)\nRESULT passed=0 failed=1\n",
               finish(second_process, 1000));
        return 1;
    }
    pump(500);
    swprintf(arguments, 64, L"publish %Ix %Ix", (ULONG_PTR)host, (ULONG_PTR)other_host);
    if (!(gpu = spawn(arguments)))
    {
        printf("FAIL setup: publisher process\nRESULT passed=0 failed=1\n");
        return 1;
    }
    ok = shows(host, RGB(255, 0, 0), 10000, &seen);
    gpu_code = finish(gpu, 20000);
    snprintf(detail, sizeof(detail), "publisher exit %lu", gpu_code);
    check("publisher resolves the first Desktop's host", gpu_code < 16 && !(gpu_code & 5), detail);
    check("publisher resolves the second Desktop's host", gpu_code < 16 && !(gpu_code & 10), detail);
    snprintf(detail, sizeof(detail), "pixel is %06lx, expected %06lx",
             (unsigned long)seen, (unsigned long)RGB(255, 0, 0));
    check("first Desktop's host under the second window", ok, detail);
    second_code = finish(second_process, 25000);
    snprintf(detail, sizeof(detail), "second process exit %lu", second_code);
    check("second Desktop's host", second_code == 0, detail);

    DestroyWindow(owner);
    printf("RESULT passed=%d failed=%d\n", passed, failed);
    return failed ? 1 : 0;
}
