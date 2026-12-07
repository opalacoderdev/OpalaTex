"""Finding the system espeak-ng, above all on Windows.

On Windows a bare DLL name cannot find an installed espeak-ng: since Python 3.8
``ctypes.CDLL`` does not search ``PATH``, and ``find_library("espeak-ng")``
looks for ``espeak-ng.dll`` while the library ships as ``libespeak-ng.dll``.
Users who had installed it were still told to install it. These tests pin that
the directory the installer recorded, or a ``PATH`` entry holding the DLL, is
loaded by full path, and that the failure message does not repeat the loader's
"could not find module" sentence once per name it tried.

Nothing here needs espeak-ng installed: the loader is replaced.
"""

import os

import pytest

from agenticblocks.blocks.speech import phonemes


class _FakeLib:
    def __init__(self):
        self.espeak_Initialize = lambda *args: 22050
        self.espeak_SetVoiceByName = lambda name: 0
        self.espeak_TextToPhonemes = lambda *args: None


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(phonemes, "_lib", None)
    monkeypatch.setattr(phonemes, "_platform_key", lambda: "win32")
    monkeypatch.setattr(phonemes.ctypes.util, "find_library", lambda name: None)
    monkeypatch.setattr(phonemes, "_windows_registry_dirs", lambda: [])
    monkeypatch.setenv("PATH", "")
    return monkeypatch


def _install(directory):
    directory.mkdir(parents=True, exist_ok=True)
    dll = directory / "libespeak-ng.dll"
    dll.write_bytes(b"")
    return os.path.normpath(str(dll))


def _loader(loadable, attempts):
    def cdll(name):
        attempts.append(name)
        if name in loadable:
            return _FakeLib()
        raise OSError(f"Could not find module '{name}' (or one of its dependencies).")
    return cdll


def test_the_directory_the_installer_recorded_is_loaded_by_full_path(windows, tmp_path):
    dll = _install(tmp_path / "eSpeak NG")
    windows.setattr(phonemes, "_windows_registry_dirs", lambda: [str(tmp_path / "eSpeak NG") + "\\"])
    attempts = []
    windows.setattr(phonemes.ctypes, "CDLL", _loader({dll}, attempts))

    assert phonemes.availability_problem() == ""
    assert attempts == [dll]


def test_a_path_entry_holding_the_dll_is_loaded_by_full_path(windows, tmp_path):
    # A bare name would not consult PATH, so the hint "put it on PATH" only
    # holds because the directory is searched here.
    dll = _install(tmp_path / "bin")
    windows.setenv("PATH", os.pathsep.join([str(tmp_path / "elsewhere"), str(tmp_path / "bin")]))
    attempts = []
    windows.setattr(phonemes.ctypes, "CDLL", _loader({dll}, attempts))

    assert phonemes.availability_problem() == ""
    assert attempts == [dll]


def test_the_same_dll_reached_twice_is_tried_once(windows, tmp_path):
    dll = _install(tmp_path / "eSpeak NG")
    windows.setattr(phonemes, "_windows_registry_dirs", lambda: [str(tmp_path / "eSpeak NG")])
    windows.setenv("PATH", str(tmp_path / "eSpeak NG"))

    assert phonemes._candidate_names().count(dll) == 1


def test_a_missing_espeak_is_reported_once_without_repeating_the_loader(windows):
    windows.setattr(phonemes.ctypes, "CDLL", _loader(set(), []))

    message = phonemes.availability_problem()

    assert message.startswith("espeak-ng was not found")
    assert "winget install eSpeak-NG.eSpeak-NG" in message
    # The loader's sentence appears for the first name only.
    assert message.count("Could not find module") == 1
    assert "also looked for espeak-ng.dll" in message


def test_a_dll_that_exists_but_will_not_load_says_why(windows, tmp_path):
    # Wrong architecture or a missing dependency is worth reading: unlike a
    # name that is simply not on the search path, it is specific.
    dll = _install(tmp_path / "eSpeak NG")
    windows.setattr(phonemes, "_windows_registry_dirs", lambda: [str(tmp_path / "eSpeak NG")])

    def cdll(name):
        if name == dll:
            raise OSError("[WinError 193] %1 is not a valid Win32 application")
        raise OSError(f"Could not find module '{name}'.")
    windows.setattr(phonemes.ctypes, "CDLL", cdll)

    message = phonemes.availability_problem()

    assert f"{dll}: [WinError 193]" in message
    assert message.count("Could not find module") == 0


def test_installing_espeak_needs_no_restart(windows, tmp_path):
    # A failed lookup is not cached, so the next request finds the new install.
    windows.setattr(phonemes.ctypes, "CDLL", _loader(set(), []))
    assert phonemes.availability_problem() != ""

    dll = _install(tmp_path / "eSpeak NG")
    windows.setattr(phonemes, "_windows_registry_dirs", lambda: [str(tmp_path / "eSpeak NG")])
    windows.setattr(phonemes.ctypes, "CDLL", _loader({dll}, []))
    assert phonemes.availability_problem() == ""


def test_a_missing_dependency_on_linux_is_named(monkeypatch):
    # On Linux the loader names what is actually missing, which is the one
    # thing the user needs to read; it must not be folded into "looked for".
    monkeypatch.setattr(phonemes, "_lib", None)
    monkeypatch.setattr(phonemes, "_platform_key", lambda: "linux")
    monkeypatch.setattr(phonemes.ctypes.util, "find_library", lambda name: None)

    def cdll(name):
        if name == "libespeak-ng.so.1":
            raise OSError("libasound.so.2: cannot open shared object file: No such file or directory")
        raise OSError(f"{name}: cannot open shared object file: No such file or directory")
    monkeypatch.setattr(phonemes.ctypes, "CDLL", cdll)

    message = phonemes.availability_problem()

    assert "libespeak-ng.so.1: libasound.so.2: cannot open shared object file" in message
    assert "also looked for libespeak-ng.so" in message
    assert "sudo apt install libespeak-ng1" in message


_LDCONFIG_LISTING = """328 libs found in cache `/etc/ld.so.cache'
	libespeak-ng.so.1 (libc6,x86-64) => {path}
	libz.so.1 (libc6,x86-64) => /usr/lib/x86_64-linux-gnu/libz.so.1
"""


def test_a_library_installed_while_the_app_runs_is_found_through_ldconfig(monkeypatch, tmp_path):
    # The loader keeps the library cache it mapped at startup, so a library
    # apt installs afterwards can stay invisible to a bare soname. ldconfig -p
    # reads the cache as it is now, and its path is loaded directly.
    so = tmp_path / "libespeak-ng.so.1"
    so.write_bytes(b"")
    monkeypatch.setattr(phonemes, "_lib", None)
    monkeypatch.setattr(phonemes, "_platform_key", lambda: "linux")
    monkeypatch.setattr(phonemes.ctypes.util, "find_library", lambda name: None)
    monkeypatch.setattr(phonemes.shutil, "which", lambda name: "/sbin/ldconfig")
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        return phonemes.subprocess.CompletedProcess(
            args, 0, stdout=_LDCONFIG_LISTING.format(path=so), stderr="")
    monkeypatch.setattr(phonemes.subprocess, "run", run)
    attempts = []
    monkeypatch.setattr(phonemes.ctypes, "CDLL", _loader({str(so)}, attempts))

    assert phonemes.availability_problem() == ""
    assert calls == [["/sbin/ldconfig", "-p"]]
    assert attempts == ["libespeak-ng.so.1", "libespeak-ng.so", str(so)]


def test_ldconfig_is_not_run_when_the_soname_loads(monkeypatch):
    monkeypatch.setattr(phonemes, "_lib", None)
    monkeypatch.setattr(phonemes, "_platform_key", lambda: "linux")
    monkeypatch.setattr(phonemes.ctypes.util, "find_library", lambda name: None)

    def run(*args, **kwargs):
        raise AssertionError("ldconfig must not run when the soname loads")
    monkeypatch.setattr(phonemes.subprocess, "run", run)
    monkeypatch.setattr(phonemes.ctypes, "CDLL", _loader({"libespeak-ng.so.1"}, []))

    assert phonemes.availability_problem() == ""
