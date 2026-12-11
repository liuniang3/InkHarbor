#include "frame.h"
#include <dwmapi.h>
#include <windowsx.h>
#include <algorithm>

namespace {
constexpr int Hit[] = {HTMINBUTTON, HTMAXBUTTON, HTCLOSE};
constexpr UINT Command[] = {SC_MINIMIZE, SC_MAXIMIZE, SC_CLOSE};
constexpr wchar_t surfaceClass[] = L"CCFrontstage.WebSurface";

void fill(HDC dc, const RECT &r, COLORREF color) {
    auto brush = CreateSolidBrush(color);
    FillRect(dc, &r, brush);
    DeleteObject(brush);
}
}

bool Frame::attach(HWND w, HINSTANCE mod) {
    window = w;
    active = GetActiveWindow() == w;
    WNDCLASSW cls{};
    cls.hInstance = mod;
    cls.lpfnWndProc = DefWindowProcW;
    cls.hCursor = LoadCursorW(nullptr, IDC_ARROW);
    cls.hbrBackground = reinterpret_cast<HBRUSH>(COLOR_WINDOW + 1);
    cls.lpszClassName = surfaceClass;
    RegisterClassW(&cls);
    surface = CreateWindowExW(0, surfaceClass, nullptr, WS_CHILD | WS_VISIBLE | WS_CLIPCHILDREN,
                              0, 0, 0, 0, w, nullptr, mod, nullptr);
    return !!surface;
}

int Frame::px(int value) const { return MulDiv(value, GetDpiForWindow(window), 96); }

RECT Frame::viewRect() const {
    RECT rc{};
    GetClientRect(window, &rc);
    if (!IsZoomed(window)) InflateRect(&rc, -px(6), -px(6));
    return rc;
}
RECT Frame::buttons() const {
    auto r = viewRect();
    r.left = r.right - 3 * px(buttonWidth);
    r.bottom = r.top + px(titleHeight);
    return r;
}

RECT Frame::layout() {
    auto r = viewRect();
    int width = std::max<LONG>(0, r.right - r.left), height = std::max<LONG>(0, r.bottom - r.top);
    if (surface && width && height) {
        SetWindowPos(surface, nullptr, r.left, r.top, width, height, SWP_NOZORDER | SWP_NOACTIVATE);
        HRGN region = CreateRectRgn(0, 0, width, height);
        HRGN notch = CreateRectRgn(std::max(0, width - 3 * px(buttonWidth) - px(dragWidth)), 0,
                                   width, px(titleHeight));
        CombineRgn(region, region, notch, RGN_DIFF);
        DeleteObject(notch);
        if (!SetWindowRgn(surface, region, TRUE)) DeleteObject(region);
        InvalidateRect(window, nullptr, FALSE);
    }
    return {0, 0, width, height};
}

int Frame::hit(POINT p) const {
    ScreenToClient(window, &p);
    const auto r = viewRect();
    if (!IsZoomed(window)) {
        const bool left = p.x < r.left, right = p.x >= r.right;
        if (p.y < r.top) return left ? HTTOPLEFT : right ? HTTOPRIGHT : HTTOP;
        if (p.y >= r.bottom) return left ? HTBOTTOMLEFT : right ? HTBOTTOMRIGHT : HTBOTTOM;
        if (left) return HTLEFT;
        if (right) return HTRIGHT;
    }
    const auto cap = buttons();
    if (p.y >= cap.top && p.y < cap.bottom && p.x < cap.right) {
        if (p.x >= cap.left) return Hit[std::clamp<int>((p.x - cap.left) / px(buttonWidth), 0, 2)];
        if (p.x >= cap.left - px(dragWidth)) return HTCAPTION;
    }
    return HTCLIENT;
}

void Frame::hilite(int hit) {
    if (hit != HTMINBUTTON && hit != HTMAXBUTTON && hit != HTCLOSE) hit = 0;
    if (hover == hit) return;
    hover = hit;
    RECT r = buttons();
    InvalidateRect(window, &r, FALSE);
}

void Frame::color(bool value) {
    if (value == dark) return;
    dark = value;
    BOOL yes = dark;
    DwmSetWindowAttribute(window, DWMWA_USE_IMMERSIVE_DARK_MODE, &yes, sizeof(yes));
    InvalidateRect(window, nullptr, FALSE);
}

void Frame::paint() {
    PAINTSTRUCT ps{};
    HDC dc = BeginPaint(window, &ps);
    // WebView and the native notch use the same titlebar surface colors.
    COLORREF bg = dark ? RGB(27, 30, 27) : RGB(249, 250, 248);
    COLORREF dim = dark ? RGB(36, 39, 36) : RGB(244, 245, 243);
    COLORREF fg = dark ? RGB(235, 239, 236) : RGB(37, 52, 46);
    COLORREF faded = dark ? RGB(147, 155, 150) : RGB(112, 123, 116);
    fill(dc, ps.rcPaint, active ? bg : dim);
    auto rc = buttons();
    const int width = px(buttonWidth), glyph = px(5);
    for (int i = 0; i < 3; ++i) {
        RECT cell{rc.left + i * width, rc.top, rc.left + (i+1) * width, rc.bottom};
        const bool selected = hover == Hit[i];
        if (selected) {
            COLORREF b = i == 2 ? (press ? RGB(176, 16, 32) : RGB(196, 43, 28))
                                : dark ? (press ? RGB(65, 71, 66) : RGB(52, 58, 53))
                                       : (press ? RGB(215, 224, 217) : RGB(230, 236, 232));
            fill(dc, cell, b);
        }
        auto pen = CreatePen(PS_SOLID, std::max(1, px(1)), selected && i == 2 ? RGB(255,255,255) : active ? fg : faded);
        auto old = SelectObject(dc, pen), original = SelectObject(dc, GetStockObject(HOLLOW_BRUSH));
        int x = (cell.left + cell.right) / 2, y = (cell.top + cell.bottom) / 2;
        if (i == 0) {
            MoveToEx(dc, x-glyph, y+px(3), nullptr); LineTo(dc, x+glyph+1, y+px(3));
        } else if (i == 1) {
            if (IsZoomed(window)) {
                int d = px(2), g = glyph-d/2;
                MoveToEx(dc, x-g+d, y-g-d, nullptr); LineTo(dc, x+g+d, y-g-d);
                LineTo(dc, x+g+d, y+g-d+1); LineTo(dc, x+g, y+g-d+1);
                Rectangle(dc, x-g, y-g, x+g+1, y+g+1);
            } else Rectangle(dc, x-glyph, y-glyph, x+glyph+1, y+glyph+1);
        } else {
            MoveToEx(dc, x-glyph, y-glyph, nullptr); LineTo(dc, x+glyph+1, y+glyph+1);
            MoveToEx(dc, x+glyph, y-glyph, nullptr); LineTo(dc, x-glyph-1, y+glyph+1);
        }
        SelectObject(dc, original); SelectObject(dc, old); DeleteObject(pen);
    }
    RECT seam{rc.left-px(dragWidth), rc.bottom-1, rc.right, rc.bottom};
    fill(dc, seam, dark ? RGB(65,70,65) : RGB(218,223,216));
    EndPaint(window, &ps);
}

void Frame::command(int hit) const {
    for (int i = 0; i < 3; ++i)
        if (hit == Hit[i]) {
            SendMessageW(window, WM_SYSCOMMAND, hit == HTMAXBUTTON && IsZoomed(window) ? SC_RESTORE : Command[i], 0);
            return;
        }
}

void Frame::menu(POINT p) const {
    HMENU menu = GetSystemMenu(window, FALSE);
    if (!menu) return;
    const bool zoomed = IsZoomed(window), mini = IsIconic(window);
    const UINT yes = MF_BYCOMMAND | MF_ENABLED, no = MF_BYCOMMAND | MF_GRAYED;
    EnableMenuItem(menu, SC_RESTORE, zoomed || mini ? yes : no);
    EnableMenuItem(menu, SC_MOVE, zoomed || mini ? no : yes);
    EnableMenuItem(menu, SC_SIZE, zoomed || mini ? no : yes);
    EnableMenuItem(menu, SC_MAXIMIZE, zoomed ? no : yes);
    EnableMenuItem(menu, SC_MINIMIZE, mini ? no : yes);
    int cmd = TrackPopupMenuEx(menu, TPM_RETURNCMD | TPM_RIGHTBUTTON | TPM_NONOTIFY, p.x, p.y, window, nullptr);
    if (cmd) PostMessageW(window, WM_SYSCOMMAND, cmd, 0);
}
