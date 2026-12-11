#include "shell.h"
#include <shlobj.h>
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
static bool shortcut(const ShellSpec &s) {
    std::wstring path = s.shortcut;
    if (path.empty()) {
        PWSTR dir = nullptr;
        if (FAILED(SHGetKnownFolderPath(FOLDERID_Programs, KF_FLAG_CREATE, nullptr, &dir)))
            return false;
        path = std::wstring(dir) + L"\\CC Frontstage.lnk";
        CoTaskMemFree(dir);
    }
    ComPtr<IShellLinkW> l;
    ComPtr<IPersistFile> pf;
    if (FAILED(link(s, nullptr, l)) || FAILED(l.As(&pf)) || FAILED(pf->Save(path.c_str(), TRUE)))
        return false;
    SHChangeNotify(SHCNE_UPDATEITEM, SHCNF_PATHW, path.c_str(), nullptr);
    return true;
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
        std::wstring resource = s.exe;
        if (s.exe != s.icon) { // Source launch: the Python executable has no application string table.
            HMODULE mod = nullptr;
            wchar_t path[32768]{};
            if (GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS |
                                       GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                                   reinterpret_cast<PCWSTR>(&registerShell), &mod) &&
                GetModuleFileNameW(mod, path, 32768))
                resource = path;
        }
        prop(ps.Get(), PKEY_AppUserModel_RelaunchDisplayNameResource, (L"@" + resource + L",-101").c_str());
        prop(ps.Get(), PKEY_AppUserModel_RelaunchIconResource, (s.icon + L",0").c_str());
        prop(ps.Get(), PKEY_AppUserModel_ID, s.id.c_str());
        ps->Commit();
    }
    return {shortcut(s), jumpList(s)};
}
} // namespace ink
