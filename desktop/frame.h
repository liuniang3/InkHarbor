#pragma once
#include <windows.h>

// The WebView has a real Win32 sibling area for the resize borders and caption
// buttons. Nothing is injected into Chromium's HWNDs; Snap sees HTMAXBUTTON
// from the top-level window, not a simulated DOM hover.
struct Frame {
    HWND window = nullptr, surface = nullptr;
    bool dark = false, active = true;
    int hover = 0, press = 0;
    static constexpr int buttonWidth = 46, dragWidth = 42, titleHeight = 42;
    bool attach(HWND, HINSTANCE);
    RECT layout();
    int hit(POINT screen) const;
    void paint();
    void hilite(int);
    void color(bool);
    void command(int) const;
    void menu(POINT screen) const;
    RECT viewRect() const;
    RECT buttons() const;
    int px(int) const;
};
