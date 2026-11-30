"""NET_SDK_DEVICEINFO must be at least as large as the native SDK's copy.

TVT NetSDK 1.3.2 (build 20251023) declares ``localVideoInputNum`` and
``netVideoInputNum`` as ``unsigned int`` (``DVR_NET_SDK.h:677-723``), so its
``sizeof(NET_SDK_DEVICEINFO)`` is 440 (0x1B8). The shipped
``libdvrnetsdk.so`` zero-fills ``lpDeviceInfo`` with 0x1B8 bytes in
``NET_SDK_Login`` and copies 0x1B8 bytes in every ``GetDeviceInfo``
implementation. A smaller ctypes buffer is overrun by the native code and the
neighbouring heap block is corrupted.
"""

from __future__ import annotations

import ctypes as ct
import os
import subprocess
import sys
import textwrap
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import pytvt
from pytvt.device_sdk import bindings as sdk
from pytvt.device_sdk.client import DeviceSession, NetSdkClient
from pytvt.device_sdk.types import NET_SDK_DEVICEINFO
from pytvt.platform_sdk.sdk import SDKClient, _structure_to_dict
from tests.test_management import _login_ready_diagnostics

# Bytes the NetSDK 1.3.2 binary writes into lpDeviceInfo (memset / memcpy size).
NATIVE_DEVICEINFO_SIZE = 0x1B8


def _pointed_size(arg: object) -> int:
    """Size of the ctypes object behind a ``byref()``/pointer argument."""
    obj = getattr(arg, "_obj", None)
    if obj is None:
        obj = arg.contents  # type: ignore[attr-defined]
    return ct.sizeof(obj)


def test_struct_reserves_native_size():
    assert ct.sizeof(NET_SDK_DEVICEINFO) >= NATIVE_DEVICEINFO_SIZE


@pytest.fixture
def mock_lib():
    lib = MagicMock()
    lib.NET_SDK_Init.return_value = True
    lib.NET_SDK_Cleanup.return_value = True
    lib.NET_SDK_SetConnectTime.return_value = True
    lib.NET_SDK_SetReconnect.return_value = True
    lib.NET_SDK_GetLastError.return_value = 0
    lib.NET_SDK_Login.return_value = 1
    lib.NET_SDK_LoginEx.return_value = 2
    lib.NET_SDK_SetNat2Addr.return_value = True
    lib.NET_SDK_Logout.return_value = True
    lib.NET_SDK_GetDeviceInfo.return_value = True
    return lib


@pytest.fixture
def client(mock_lib):
    with patch("pytvt.device_sdk.client.load_sdk", return_value=mock_lib):
        c = NetSdkClient()
        yield c
        c.cleanup()


class TestDeviceSdkCallSitesPassNativeSizedBuffer:
    def test_login(self, client, mock_lib):
        seen: list[int] = []

        def _login(_host, _port, _user, _password, info_ptr):
            seen.append(_pointed_size(info_ptr))
            return 1

        mock_lib.NET_SDK_Login.side_effect = _login
        client.login("10.0.0.1", "admin", "pass")
        assert seen and seen[0] >= NATIVE_DEVICEINFO_SIZE

    def test_login_nat(self, client, mock_lib):
        seen: list[int] = []

        def _login_ex(_host, _port, _user, _password, info_ptr, _connect_type, _device_sn):
            seen.append(_pointed_size(info_ptr))
            return 2

        mock_lib.NET_SDK_LoginEx.side_effect = _login_ex
        with patch("pytvt.device_sdk.client.ensure_nat_support"):
            client.login_nat("ABC123456", "admin", "pass")
        assert seen and seen[0] >= NATIVE_DEVICEINFO_SIZE

    def test_device_info(self, client, mock_lib):
        seen: list[int] = []

        def _get_info(_handle, info_ptr):
            seen.append(_pointed_size(info_ptr))
            return True

        mock_lib.NET_SDK_GetDeviceInfo.side_effect = _get_info
        sdk.bind(mock_lib)
        DeviceSession(handle=1, client=client).device_info()
        assert seen and seen[0] >= NATIVE_DEVICEINFO_SIZE


class TestPlatformSdkCallSitesPassNativeSizedBuffer:
    def _make_client(self) -> tuple[SDKClient, MagicMock]:
        lib = MagicMock(spec=ct.CDLL)
        lib.NET_SDK_Init = MagicMock(return_value=True)
        lib.NET_SDK_Login = MagicMock(return_value=42)
        lib.NET_SDK_Logout = MagicMock(return_value=True)
        lib.NET_SDK_GetDeviceInfo = MagicMock(return_value=True)
        lib.NET_SDK_GetLastError = MagicMock(return_value=0)
        client = SDKClient(lib, "192.168.1.1", 6003, symbol_registry=_login_ready_diagnostics().symbols)
        return client, lib

    def test_login_and_get_server_info(self):
        client, lib = self._make_client()
        login_sizes: list[int] = []
        info_sizes: list[int] = []

        def _login(_host, _port, _user, _password, info_ptr):
            login_sizes.append(_pointed_size(info_ptr))
            return 42

        def _get_info(_handle, info_ptr):
            info_sizes.append(_pointed_size(info_ptr))
            info = ct.cast(info_ptr, ct.POINTER(NET_SDK_DEVICEINFO)).contents
            info.deviceProduct = b"TD-A510"
            return True

        lib.NET_SDK_Login.side_effect = _login
        lib.NET_SDK_GetDeviceInfo.side_effect = _get_info
        client.login("admin", "secret")
        server_info = client.get_server_info()

        assert login_sizes and login_sizes[0] >= NATIVE_DEVICEINFO_SIZE
        assert info_sizes and info_sizes[0] >= NATIVE_DEVICEINFO_SIZE
        # Reserve padding is not device data and must not leak into raw_data.
        assert not any(key.startswith("_") for key in server_info.raw_data)


def test_structure_to_dict_skips_private_padding_fields():
    class _Padded(ct.Structure):
        _fields_ = [("value", ct.c_uint), ("_reserve", ct.c_ubyte * 4)]

    assert _structure_to_dict(_Padded(value=7)) == {"value": 7}


# ── Corruption mechanism, reproduced without the native library ────

_REPRO_SCRIPT = textwrap.dedent(
    """
    import ctypes as ct
    import gc
    import sys
    from unittest.mock import MagicMock, patch

    from pytvt.device_sdk.client import NetSdkClient

    NATIVE_SIZE = 0x1B8
    mode = sys.argv[1]

    def native_login(_host, _port, _user, _password, info_ptr):
        # What NetSDK 1.3.2 NET_SDK_Login does first: memset(lpDeviceInfo, 0, 0x1B8).
        ct.memset(ct.addressof(info_ptr._obj), 0, NATIVE_SIZE)
        return 1

    if mode == "legacy_428_buffer":
        # Control: the pre-fix 428-byte layout, overrun the same way.
        buf = (ct.c_ubyte * 428)()
        ct.memset(ct.addressof(buf), 0, NATIVE_SIZE)
        del buf
    else:
        lib = MagicMock()
        lib.NET_SDK_Init.return_value = True
        lib.NET_SDK_GetLastError.return_value = 0
        lib.NET_SDK_Login.side_effect = native_login
        with patch("pytvt.device_sdk.client.load_sdk", return_value=lib):
            client = NetSdkClient()
            session = client.login("10.0.0.1", "admin", "pass")
            del session
    gc.collect()
    # Allocate/free a little more so a damaged neighbour is touched as well.
    junk = [bytearray(400) for _ in range(256)]
    del junk
    gc.collect()
    print("clean-exit")
    """
)


def _run_repro(mode: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    script = tmp_path / "deviceinfo_overrun_repro.py"
    script.write_text(_REPRO_SCRIPT)
    src_root = str(Path(pytvt.__file__).resolve().parent.parent)
    env = {
        **os.environ,
        "PYTHONMALLOC": "debug",
        "PYTHONPATH": src_root,
        "PYTHONFAULTHANDLER": "",
    }
    return subprocess.run(
        [sys.executable, str(script), mode],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )


def _looks_like_heap_corruption(result: subprocess.CompletedProcess[str]) -> bool:
    return result.returncode != 0 and (
        "Debug memory block" in result.stderr
        or "Fatal Python error" in result.stderr
        or "bad trailing pad byte" in result.stderr
        or result.returncode < 0
    )


def test_repro_harness_detects_overrun_of_legacy_428_byte_buffer(tmp_path):
    """Control: the debug allocator catches a 0x1B8 memset into a 428-byte block."""
    result = _run_repro("legacy_428_buffer", tmp_path)
    assert _looks_like_heap_corruption(result), (result.returncode, result.stderr[-2000:])


def test_login_with_native_sized_memset_does_not_corrupt_heap(tmp_path):
    result = _run_repro("login", tmp_path)
    assert result.returncode == 0, result.stderr[-2000:]
    assert "clean-exit" in result.stdout
    assert "Debug memory block" not in result.stderr
