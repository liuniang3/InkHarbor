#include "shell.h"
#include <shlobj.h>
#include <filesystem>
#include <propkey.h>
#include <propvarutil.h>
#include <wrl/client.h>

using Microsoft::WRL::ComPtr;
namespace ink {
struct Command {
    int id;
    PCWSTR arg, label;
};
static const Command commands[] = {{Open, L"open", L"打开 CC Frontstage"},
                                   {New, L"new", L"新建对话"},
                                   {Project, L"project", L"添加项目文件夹…"},
                                   {Search, L"search", L"搜索会话"},
                                   {Settings, L"settings", L"连接与设置"},
                                   {Updates, L"updates", L"软件更新"},
                                   {Quit, L"quit", L"退出 CC Frontstage…"}};
const wchar_t *actionName(int id) {
    for (auto &c : commands)
        if (c.id == id)
            return c.arg;
    return L"";
}
HMENU trayMenu() {
    HMENU menu = CreatePopupMenu();
    for (auto &c : commands) {
        if (c.id == New || c.id == Settings || c.id == Quit)
            AppendMenuW(menu, MF_SEPARATOR, 0, nullptr);
        AppendMenuW(menu, MF_STRING, c.id, c.label);
    }
    SetMenuDefaultItem(menu, Open, FALSE);
    return menu;
}
static HRESULT prop(IPropertyStore *store, REFPROPERTYKEY key, PCWSTR text) {
    PROPVARIANT value{};
    HRESULT hr = InitPropVariantFromString(text, &value);
    if (SUCCEEDED(hr))
        hr = store->SetValue(key, value);
    PropVariantClear(&value);
    return hr;
}
static HRESULT link(const ShellSpec &s, const Command *task, ComPtr<IShellLinkW> &out) {
    HRESULT hr = CoCreateInstance(CLSID_ShellLink, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&out));
    if (FAILED(hr))
        return hr;
    std::wstring args = s.args;
    if (task) {
        if (!args.empty())
            args += L" ";
        args += L"--action ";
        args += task->arg;
    }
    if (FAILED(hr = out->SetPath(s.exe.c_str())) || FAILED(hr = out->SetArguments(args.c_str())) ||
        FAILED(hr = out->SetIconLocation(s.icon.c_str(), 0)))
        return hr;
    ComPtr<IPropertyStore> ps;
    if (FAILED(hr = out.As(&ps)) || FAILED(hr = prop(ps.Get(), PKEY_AppUserModel_ID, s.id.c_str())))
        return hr;
    if (task && FAILED(hr = prop(ps.Get(), PKEY_Title, task->label)))
        return hr;
    return ps->Commit();
}
namespace fs = std::filesystem;
static fs::path knownFolder(REFKNOWNFOLDERID id) {
    PWSTR value = nullptr;
    if (FAILED(SHGetKnownFolderPath(id, KF_FLAG_DEFAULT, nullptr, &value))) return {};
    fs::path result(value);
    CoTaskMemFree(value);
    return result;
}
static bool samePath(PCWSTR a, PCWSTR b) { return CompareStringOrdinal(a, -1, b, -1, TRUE) == CSTR_EQUAL; }
static void updated(const fs::path &item) {
    SHChangeNotify(SHCNE_UPDATEITEM, SHCNF_PATHW | SHCNF_FLUSHNOWAIT, item.c_str(), nullptr);
}
// Load the existing shell link, not a replacement: preserve arguments, hotkeys,
// show state, working directory, AppUserModelID and other property-store data.
static bool repairIcon(const ShellSpec &s, const fs::path &file, bool &changed) {
    ComPtr<IShellLinkW> l;
    ComPtr<IPersistFile> pf;
    wchar_t value[32768]{};
    if (FAILED(CoCreateInstance(CLSID_ShellLink, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&l))) ||
        FAILED(l.As(&pf)) || FAILED(pf->Load(file.c_str(), STGM_READWRITE)) ||
        l->GetPath(value, ARRAYSIZE(value), nullptr, 0) != S_OK || !samePath(value, s.exe.c_str())) return false;
    if (s.exe != s.displayResource) {  // A source launcher shares pythonw with other scripts.
        if (FAILED(l->GetArguments(value, ARRAYSIZE(value)))) return false;
        int n = 0, m = 0;
        auto actual = CommandLineToArgvW(value, &n), own = CommandLineToArgvW(s.args.c_str(), &m);
        bool ours = actual && own && n && m && samePath(actual[0], own[0]);
        LocalFree(actual); LocalFree(own);
        if (!ours) return false;
    }
    int index = -1;
    if (SUCCEEDED(l->GetIconLocation(value, ARRAYSIZE(value), &index)) && index == 0 && samePath(value, s.icon.c_str())) return true;
    if (FAILED(l->SetIconLocation(s.icon.c_str(), 0)) || FAILED(pf->Save(file.c_str(), TRUE))) return false;
    changed = true;
    updated(file);
    return true;
}
static void scanLinks(const ShellSpec &s, const fs::path &dir, bool recurse, bool &changed, const fs::path &primary) {
    if (dir.empty()) return;
    WIN32_FIND_DATAW fd{};
    HANDLE find = FindFirstFileW((dir / L"*").c_str(), &fd);
    if (find == INVALID_HANDLE_VALUE) return;
    do {
        if (!wcscmp(fd.cFileName, L".") || !wcscmp(fd.cFileName, L"..") || (fd.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT)) continue;
        auto file = dir / fd.cFileName;
        if (fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) {
            if (recurse) scanLinks(s, file, true, changed, primary);
        } else if (samePath(file.extension().c_str(), L".lnk") && !samePath(file.c_str(), primary.c_str())) {
            repairIcon(s, file, changed);
        }
    } while (FindNextFileW(find, &fd));
    FindClose(find);
}
static bool shortcuts(const ShellSpec &s) {
    const bool local = !s.shortcut.empty(); // Explicit profiles never edit the user's real shell folders.
    const auto root = fs::path(s.shortcut).parent_path();
    const auto programs = local ? root / L"Shell/Programs" : knownFolder(FOLDERID_Programs);
    const auto desktop = local ? root / L"Shell/Desktop" : knownFolder(FOLDERID_Desktop);
    auto pinned = local ? root / L"Shell/User Pinned" : knownFolder(FOLDERID_UserPinned);
    if (!pinned.empty()) pinned /= L"TaskBar";
    const auto primary = local ? fs::path(s.shortcut) : programs / L"CC Frontstage.lnk";
    bool changed = s.newIcon, ok = false;
    if (local || !programs.empty()) {
        if (GetFileAttributesW(primary.c_str()) != INVALID_FILE_ATTRIBUTES) {
            ok = repairIcon(s, primary, changed);
        } else if (GetLastError() == ERROR_FILE_NOT_FOUND) {
            ComPtr<IShellLinkW> l; ComPtr<IPersistFile> pf;
            ok = SUCCEEDED(link(s, nullptr, l)) && SUCCEEDED(l.As(&pf)) && SUCCEEDED(pf->Save(primary.c_str(), TRUE));
            if (ok) { changed = true; updated(primary); }
        }
    }
    scanLinks(s, programs, true, changed, primary);
    scanLinks(s, desktop, false, changed, primary);
    scanLinks(s, pinned, false, changed, primary);
    if (changed) {
        updated(s.exe);
        SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST | SHCNF_FLUSHNOWAIT, nullptr, nullptr);
    }
    return ok;
}
static bool jumpList(const ShellSpec &s) {
    ComPtr<ICustomDestinationList> list;
    ComPtr<IObjectArray> removed;
    UINT slots = 0;
    HRESULT hr = CoCreateInstance(CLSID_DestinationList, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&list));
    if (SUCCEEDED(hr)) {
        hr = list->SetAppID(s.id.c_str());
    }
    if (SUCCEEDED(hr)) {
        hr = list->BeginList(&slots, IID_PPV_ARGS(&removed));
    }
    if (FAILED(hr)) {
        return false;
    }

    ComPtr<IObjectCollection> entries;
    hr = CoCreateInstance(CLSID_EnumerableObjectCollection, nullptr, CLSCTX_INPROC_SERVER,
                          IID_PPV_ARGS(&entries));
    for (auto &c : commands) {
        if (FAILED(hr))
            break;
        if (c.id == Open || c.id == Quit)
            continue; // Windows supplies launch/close/pin itself.
        ComPtr<IShellLinkW> l;
        if (SUCCEEDED(hr = link(s, &c, l)))
            hr = entries->AddObject(l.Get());
    }
    if (SUCCEEDED(hr)) {
        hr = list->AddUserTasks(entries.Get());
    }
    if (SUCCEEDED(hr)) {
        hr = list->CommitList();
    }
    if (FAILED(hr))
        list->AbortList();
    return SUCCEEDED(hr);
}
ShellStatus registerShell(HWND window, const ShellSpec &s) {
    ComPtr<IPropertyStore> ps;
    if (SUCCEEDED(SHGetPropertyStoreForWindow(window, IID_PPV_ARGS(&ps)))) {
        // Use only the stable launcher and its nonsecret profile selector, never the loopback URI.
        std::wstring command = L"\"" + s.exe + L"\"" + (s.args.empty() ? L"" : L" " + s.args);
        prop(ps.Get(), PKEY_AppUserModel_RelaunchCommand, command.c_str());
        prop(ps.Get(), PKEY_AppUserModel_RelaunchDisplayNameResource, (L"@" + s.displayResource + L",-101").c_str());
        prop(ps.Get(), PKEY_AppUserModel_RelaunchIconResource, (s.icon + L",0").c_str());
        prop(ps.Get(), PKEY_AppUserModel_ID, s.id.c_str());
        ps->Commit();
    }
    return {shortcuts(s), jumpList(s)};
}
} // namespace ink
