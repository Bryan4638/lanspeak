"""Abrir al iniciar sesión: ficheros de macOS (LaunchAgent) y Linux (autostart)."""

import plistlib
import sys

import pytest

from app import config
from app.core import autostart


def test_macos_launch_agent(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    cmd = ["/usr/bin/open", "-a", "/Applications/LanSpeak.app", "--args"]
    assert not autostart.is_enabled(home=tmp_path)
    assert autostart.set_enabled(True, cmd, home=tmp_path)
    assert autostart.is_enabled(home=tmp_path)
    plist = plistlib.loads((tmp_path / "Library/LaunchAgents/app.lanspeak.LanSpeak.plist").read_bytes())
    assert plist["RunAtLoad"] and plist["ProgramArguments"] == [*cmd, "--background"]
    assert autostart.set_enabled(False, cmd, home=tmp_path)
    assert not autostart.is_enabled(home=tmp_path)
    assert autostart.set_enabled(False, cmd, home=tmp_path)  # quitarlo dos veces no falla


def test_linux_desktop_entry(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert autostart.set_enabled(True, ["/home/ana/Apps/LanSpeak 1.AppImage"], home=tmp_path)
    text = (tmp_path / ".config/autostart/lanspeak.desktop").read_text()
    assert 'Exec="/home/ana/Apps/LanSpeak 1.AppImage" --background' in text
    assert autostart.is_enabled(home=tmp_path)
    autostart.set_enabled(False, ["x"], home=tmp_path)
    assert not autostart.is_enabled(home=tmp_path)


def test_source_checkout_is_not_supported():
    assert not autostart.supported()  # en los tests no estamos «congelados» (PyInstaller)


def test_background_flag():
    assert config.parse_args(["--profile", "t-bg", "--background"]).background
    assert not config.parse_args(["--profile", "t-bg"]).background
