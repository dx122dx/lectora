# -*- coding: utf-8 -*-
"""typemode：模式解析与 typeguard hook 安装/卸载。"""
import os

import pytest

from lectora import typecheck as tc


@pytest.fixture(autouse=True)
def _clean():
    tc.uninstall()
    tc.reset()
    os.environ.pop("READER_TYPE_MODE", None)
    yield
    tc.uninstall()
    tc.reset()
    os.environ.pop("READER_TYPE_MODE", None)


def test_resolve_mode_default():
    assert tc.resolve_mode(["prog"], {}) == tc.Mode.PRODUCTIVE


def test_resolve_mode_env():
    assert tc.resolve_mode(
        ["prog"], {"READER_TYPE_MODE": "trace"}) == tc.Mode.TRACE


def test_resolve_mode_cli_short():
    """``-c`` 形式保留为内部 / 直调能力。"""
    assert tc.resolve_mode(
        ["prog", "-ctype.mode=debug"], {}) == tc.Mode.DEBUG


def test_resolve_mode_cli_define():
    """``-D`` 是引导键的用户入口（``-c`` 不接受引导键）。"""
    assert tc.resolve_mode(
        ["prog", "-Dtype.mode=debug"], {}) == tc.Mode.DEBUG


def test_resolve_strict_cli_define():
    assert tc.resolve_strict(
        ["prog", "-Dtype.strict=true"], {}) is True


def test_resolve_mode_cli_long():
    assert tc.resolve_mode(
        ["prog", "--type-mode", "optimized"], {}) == tc.Mode.OPTIMIZED


def test_resolve_mode_cli_overrides_env():
    assert tc.resolve_mode(
        ["prog", "-ctype.mode=trace"],
        {"READER_TYPE_MODE": "debug"}) == tc.Mode.TRACE


def test_productive_install_no_hook():
    tc.set_mode(tc.Mode.PRODUCTIVE)
    assert tc.install() is None
    assert tc.typecheck_enabled() is False
    assert tc.boundary_enabled() is True


def test_optimized_install_no_hook_and_no_boundary():
    tc.set_mode(tc.Mode.OPTIMIZED)
    assert tc.install() is None
    assert tc.typecheck_enabled() is False
    assert tc.boundary_enabled() is False


def test_trace_install_enables_typecheck():
    tc.set_mode(tc.Mode.TRACE)
    hook = tc.install()
    try:
        assert hook is not None
        assert tc.typecheck_enabled() is True
        assert tc.boundary_enabled() is True
    finally:
        tc.uninstall()


def test_debug_install_enables_typecheck():
    tc.set_mode(tc.Mode.DEBUG)
    hook = tc.install()
    try:
        assert hook is not None
        assert tc.typecheck_enabled() is True
    finally:
        tc.uninstall()


def test_install_idempotent():
    tc.set_mode(tc.Mode.TRACE)
    h1 = tc.install()
    h2 = tc.install()
    assert h1 is h2
    tc.uninstall()


def test_uninstall_is_safe_when_no_hook():
    tc.uninstall()  # 不应抛错


def test_autoinstall_uses_critical_packages():
    mode = tc.autoinstall(["prog", "-ctype.mode=debug"], {})
    try:
        assert mode == tc.Mode.DEBUG
        assert tc.typecheck_enabled() is True
    finally:
        tc.uninstall()
