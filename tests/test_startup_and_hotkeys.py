# -*- coding: utf-8 -*-
"""启动项、全局唤回键、任务栏隐藏：每一条都得是真的，且失败要说得出来。

这几项的共同风险是「界面说开了，系统里其实没有」：
- 开机自启写的是注册表，路径指向别处时开机什么也不会发生；
- 全局热键可能被别的程序占着，注册不上；
- 任务栏按钮藏掉后，托盘若没建起来就没有可见入口。

所以测试盯的是三件事：状态来自读回、失败会说原因、入口不可靠时拒绝生效。
"""
from pathlib import Path

import pytest

from core import autostart
from core import shortcuts as site_list
from ui import keymap
from ui import hotkey

ROOT = Path(__file__).resolve().parents[1]


def _read(*parts) -> str:
    return ROOT.joinpath(*parts).read_text(encoding="utf-8")


# ---------- 设置键：键位表与站点清单不许共用同一个键 ----------

def test_keymap_and_site_list_do_not_share_a_settings_key():
    """老版本两者都写 settings["shortcuts"]，结果互相覆盖：
    改键之后快捷站点整份消失，有站点时改键又不生效。"""
    settings = {"shortcuts": site_list.defaults()}
    keymap.save(settings, {**keymap.resolve(), "quit": "<Control-Shift-q>"})
    assert site_list.load(settings) == site_list.defaults(), "改键不许动到站点清单"
    assert keymap.load(settings)["quit"] == "<Control-Shift-q>"
    assert settings["shortcuts"] and isinstance(settings["shortcuts"], list)
    assert isinstance(settings["keymap"], dict)


def test_keymap_only_stores_what_differs_from_defaults():
    settings = {}
    keymap.save(settings, keymap.resolve())
    assert settings["keymap"] == {}, "与出厂一致就不该往设置里灌默认值"


def test_legacy_dict_in_shortcuts_is_migrated():
    legacy = {"shortcuts": {"quit": "<Control-Shift-q>"}}
    assert keymap.migrate_legacy(legacy) is True
    assert legacy["keymap"]["quit"] == "<Control-Shift-q>"
    assert "shortcuts" not in legacy, "挪走后旧键必须删掉，否则下次还会覆盖站点清单"
    assert keymap.migrate_legacy({"shortcuts": []}) is False, "列表形态的站点清单不算迁移对象"


def test_store_splits_legacy_key_on_load(tmp_path, monkeypatch):
    from core import store
    settings_file = tmp_path / "settings.json"
    settings_file.write_text('{"shortcuts": {"quit": "<Control-Shift-q>"}}', encoding="utf-8")
    monkeypatch.setattr(store, "SETTINGS_FILE", str(settings_file))
    loaded = store.load_settings()
    assert loaded["keymap"] == {"quit": "<Control-Shift-q>"}
    assert "shortcuts" not in loaded


def test_settings_defaults_declare_the_new_items():
    src = _read("core", "store.py")
    for key in ('"hotkey"', '"start_hidden"', '"hide_taskbar"'):
        assert key in src, f"设置默认值缺 {key}"


# ---------- 全局热键：写法、解析、失败原因 ----------

def test_spec_parsing_covers_modifiers_and_keys():
    mods, vk = hotkey.parse_spec("Ctrl+Alt+R")
    assert mods == hotkey.MOD_CONTROL | hotkey.MOD_ALT
    assert vk == 0x52
    mods, vk = hotkey.parse_spec("Shift+F5")
    assert mods == hotkey.MOD_SHIFT and vk == 0x74
    assert hotkey.spec_label("Ctrl+Alt+R") == "Ctrl+Alt+R"
    assert hotkey.spec_label("alt+ctrl+r") == "Ctrl+Alt+R"


@pytest.mark.parametrize("bad", ["", "R", "Ctrl", "Ctrl+Alt+鼠标", "Ctrl+Alt+R+Q", "Ctrl+Shift"])
def test_spec_rejects_what_cannot_register(bad):
    with pytest.raises(ValueError):
        hotkey.parse_spec(bad)


def test_hotkey_failure_keeps_a_reason():
    on_linux = hotkey.GlobalHotkey(lambda: None, "Ctrl+Alt+R")
    if hotkey.sys.platform == "win32":
        pytest.skip("Windows 上注册可能成功，这条只在没有 RegisterHotKey 的系统上成立")
    assert on_linux.start() is False
    assert "Windows" in on_linux.error, "失败原因要写给人看，不能是空串"


def test_global_and_in_window_keys_cross_check():
    """全局键是系统级抢占，两处必须互相判重，不能各管一段。"""
    from ui.hotkey import tk_sequence
    assert tk_sequence("Ctrl+Alt+R") == "<Control-Alt-r>"
    assert keymap.canon(tk_sequence("Ctrl+Alt+R")) == keymap.canon("<Control-Alt-r>")
    win = _read("ui", "main_window.py")
    assert "def global_key_clash" in win
    body = win.split("def global_key_clash", 1)[1].split("\n    def ", 1)[0]
    assert "keymap.load(self.settings)" in body, "判重要对当前生效的键位表，而不是出厂值"
    save_body = win.split("def _open_keymap", 1)[1].split("\n    def ", 1)[0]
    assert "kept[aid] = self._keys.get(aid, seq)" in save_body, "反向冲突要把那一项退回原键"


# ---------- 开机自启：状态来自注册表读回 ----------

def test_status_parsing_covers_the_four_states():
    cmd = '"C:\\Apps\\Relay\\Relay.exe"'
    assert autostart.parse(None, cmd)["state"] == autostart.STATE_OFF
    assert autostart.parse(cmd, cmd)["state"] == autostart.STATE_ON
    stale = autostart.parse('"D:\\old\\Relay\\Relay.exe"', cmd)
    assert stale["state"] == autostart.STATE_STALE
    assert stale["raw"] == '"D:\\old\\Relay\\Relay.exe"'
    assert autostart.parse(None, cmd, ok_supported=False)["state"] == autostart.STATE_UNSUPPORTED


def test_command_is_quoted_for_paths_with_spaces():
    cmd, note = autostart.launch_command()
    assert cmd.startswith('"') and note
    assert autostart._normalize(cmd) == autostart._normalize('"' + cmd.strip('"') + '"')


def test_unsupported_system_says_so_instead_of_pretending():
    if autostart.supported():
        pytest.skip("Windows 上本来就能写启动项")
    st = autostart.status()
    assert st["state"] == autostart.STATE_UNSUPPORTED
    ok, msg = autostart.enable()
    assert ok is False and msg


def test_enable_reads_back_before_claiming_success():
    src = _read("core", "autostart.py")
    body = src.split("def enable()", 1)[1].split("def disable()", 1)[0]
    assert "_read_raw()" in body, "写完之后必须读回"
    assert "return True" in body and "启动项没有生效" in body


# ---------- 任务栏按钮：藏之前先确认回得来的路 ----------

def test_taskbar_hiding_refuses_without_a_tray():
    win = _read("ui", "main_window.py")
    body = win.split("def set_hide_taskbar", 1)[1].split("\n    def ", 1)[0]
    assert "self.tray_up()" in body
    assert body.index("tray_up()") < body.index("apply_taskbar_style"), \
        "必须先确认通知区图标真的在，才允许藏任务栏按钮"
    assert "没有可见入口" in body, "拒绝时要说明为什么"


def test_taskbar_style_is_read_back():
    src = _read("ui", "window_style.py")
    assert "WS_EX_TOOLWINDOW" in src and "WS_EX_APPWINDOW" in src
    assert "is_taskbar_hidden(root)" in src.split("def apply_taskbar_style", 1)[1], \
        "成功与否以读回为准，不看调用有没有报错"


def test_privacy_options_are_persisted_and_applied_at_launch():
    win = _read("ui", "main_window.py")
    assert "_apply_launch_prefs" in win
    assert 'self.after(760' in win or "root.after(760" in win, "启动偏好要在托盘就绪后再应用"
    for key in ("start_hidden", "hide_taskbar"):
        assert f'settings["{key}"]' in win or f"settings.get(\"{key}\")" in win


# ---------- 配置页：入口存在且每项现场生效 ----------

def test_config_page_has_the_startup_row():
    win = _read("ui", "main_window.py")
    assert '"启动与键盘"' in win
    assert "StartupDialog(self.root, host=self)" in win


def test_startup_dialog_reads_real_state_not_cached_booleans():
    src = _read("ui", "dialogs.py")
    body = src.split("class StartupDialog", 1)[1].split("\nclass ", 1)[0]
    assert "autostart.status()" in body, "启动项状态必须现场读注册表"
    assert "self.host.hotkey_state()" in body, "热键状态必须来自真实注册结果"
    assert 'RoundedButton(btns, "保存"' not in body, "这类动作没有「稍后提交」的余地"
    assert "def refresh" in body


def test_dialog_copy_never_promises_a_key_that_is_not_registered():
    src = _read("ui", "dialogs.py")
    body = src.split("class HelpDialog", 1)[1]
    assert "Ctrl+Alt+R" not in body, "帮助页不许写死组合，键名来自注册成功的对象"
    assert "{hotkey_tail}" in body
