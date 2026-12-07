"""Text to IPA phonemes through the system espeak-ng, over ctypes.

**Why the system library, and never a bundled copy.** espeak-ng is GPL-3.0, and
so is every Python package that vendors it -- which is exactly why ``piper-tts``
relicensed from MIT (1.2.0) to GPL-3.0-or-later (1.3.0) when it absorbed
espeak-ng. Loading the library the user already has is *use*, not distribution:
nothing copyleft is shipped, and a host that does not have it gets a precise
instruction instead of a broken feature.

The library is found through ``ctypes.util.find_library`` and the platform's
usual sonames, and espeak-ng locates its own data directory when initialized
with a NULL path, so nothing here hardcodes a filesystem layout.

Windows needs more than a name. Since Python 3.8 ``ctypes.CDLL`` resolves a
bare DLL name without consulting ``PATH``, and ``find_library("espeak-ng")``
looks for ``espeak-ng.dll`` while the library ships as ``libespeak-ng.dll`` --
so a bare name never finds an installed espeak-ng. The directory comes instead
from where the installation says it is: the ``Path`` value the official eSpeak
NG installer writes under the ``SOFTWARE/eSpeak NG`` registry key, then any
``PATH`` entry that holds the DLL. Either is loaded by its full path. On Linux,
when the soname fails, ``ldconfig -p`` supplies the full path from the current
library cache, so a library installed while the app runs is found at once.

espeak-ng keeps the selected voice in global state and is not reentrant, so
every call into it is serialized by one module-level lock.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass

# espeak_AUDIO_OUTPUT: synchronous, so nothing tries to open an audio device --
# this process only ever asks for phonemes.
_AUDIO_OUTPUT_SYNCHRONOUS = 0x02
_CHARS_UTF8 = 1
# phonememode bit 1: return the International Phonetic Alphabet as UTF-8.
_PHONEMES_IPA = 0x02

# Tried in order. `find_library` first, because it honours the platform's own
# search rules; the explicit names cover hosts where it returns nothing.
_LIBRARY_NAMES = {
    "linux": ("libespeak-ng.so.1", "libespeak-ng.so"),
    "darwin": ("libespeak-ng.1.dylib", "libespeak-ng.dylib"),
    "win32": ("libespeak-ng.dll", "espeak-ng.dll"),
}

_INSTALL_HINT = {
    "linux": "install the espeak-ng library (Debian/Ubuntu: 'sudo apt install libespeak-ng1', Fedora: 'sudo dnf install espeak-ng')",
    "darwin": "install espeak-ng (Homebrew: 'brew install espeak-ng')",
    "win32": "install eSpeak NG ('winget install eSpeak-NG.eSpeak-NG', or the .msi from https://github.com/espeak-ng/espeak-ng/releases)",
}

# Written by the official eSpeak NG Windows installer: its install directory.
_WINDOWS_REGISTRY_KEY = r"SOFTWARE\eSpeak NG"
_WINDOWS_DLL = "libespeak-ng.dll"

# Where ldconfig lives when /sbin is not on the PATH of a desktop session.
_LDCONFIG_FALLBACKS = ("/sbin/ldconfig", "/usr/sbin/ldconfig")


class PhonemizerError(RuntimeError):
    """Raised when text cannot be converted to phonemes.

    ``kind`` is ``"not_installed"`` when the host simply has no espeak-ng --
    a condition the user can fix and must be told about specifically -- and
    ``"failed"`` for anything else.
    """

    def __init__(self, message: str, kind: str = "failed") -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class Clause:
    """One spoken clause: its IPA phonemes and the punctuation that ended it.

    espeak returns a clause at a time and drops the terminator, but a Piper
    voice has ids for ``.``, ``,``, ``?`` and ``!`` and uses them for prosody.
    Recovering the terminator from the source span is what keeps a question
    sounding like a question.
    """

    phonemes: str
    terminator: str = ""


_lock = threading.Lock()
_lib = None
_initialized = False
_current_voice = ""


def _platform_key() -> str:
    if sys.platform.startswith("linux"):
        return "linux"
    if sys.platform == "darwin":
        return "darwin"
    if sys.platform in ("win32", "cygwin"):
        return "win32"
    return "linux"


def install_hint() -> str:
    """Return a platform-specific instruction for installing espeak-ng."""
    return _INSTALL_HINT[_platform_key()]


def _windows_registry_dirs() -> list[str]:
    """Return the install directories the eSpeak NG installer recorded."""
    try:
        import winreg
    except ImportError:
        return []

    found = []
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, _WINDOWS_REGISTRY_KEY) as key:
                value, _ = winreg.QueryValueEx(key, "Path")
        except OSError:
            continue
        if isinstance(value, str) and value.strip():
            found.append(value.strip())
    return found


def _windows_dll_paths() -> list[str]:
    """Return full paths to every libespeak-ng.dll the installation points at."""
    directories = _windows_registry_dirs()
    directories += [d for d in os.environ.get("PATH", "").split(os.pathsep) if d.strip()]
    paths = []
    for directory in directories:
        candidate = os.path.join(directory.strip().strip('"'), _WINDOWS_DLL)
        if os.path.isfile(candidate):
            paths.append(os.path.normpath(candidate))
    return paths


def _ldconfig_paths() -> list[str]:
    """Return full paths to espeak-ng as the system library cache lists it now.

    The dynamic loader maps ``/etc/ld.so.cache`` once per process, so a
    library the package manager installed after that may stay invisible to a
    bare soname until the app restarts. ``ldconfig -p`` runs as a new process
    and reads the cache as it is now; loading its path directly makes an
    install take effect at once.
    """
    executable = shutil.which("ldconfig") or next(
        (path for path in _LDCONFIG_FALLBACKS if os.path.isfile(path)), ""
    )
    if not executable:
        return []
    try:
        listing = subprocess.run(
            [executable, "-p"], capture_output=True, text=True, timeout=10,
            env={**os.environ, "LC_ALL": "C"},
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []

    sonames = _LIBRARY_NAMES["linux"]
    paths = []
    # Lines read "libespeak-ng.so.1 (libc6,x86-64) => /usr/lib/.../libespeak-ng.so.1".
    for line in listing.splitlines():
        entry, arrow, path = line.strip().partition(" => ")
        if arrow and entry.split(" ", 1)[0] in sonames and os.path.isfile(path):
            paths.append(path)
    return paths


def _candidate_names() -> tuple[str, ...]:
    platform = _platform_key()
    candidates = []
    if platform == "win32":
        candidates += _windows_dll_paths()
    found = ctypes.util.find_library("espeak-ng")
    if found:
        candidates.append(found)
    candidates += _LIBRARY_NAMES[platform]

    unique = []
    seen = set()
    for name in candidates:
        key = os.path.normcase(name)
        if key not in seen:
            seen.add(key)
            unique.append(name)
    return tuple(unique)


def _all_candidates():
    """Yield every name to try, running ``ldconfig`` only if the rest failed."""
    names = _candidate_names()
    yield from names
    if _platform_key() == "linux":
        for path in _ldconfig_paths():
            if path not in names:
                yield path


def _load_library():
    global _lib, _initialized
    if _lib is not None:
        return _lib

    # The loader's message is kept for the first name tried -- on Linux it
    # names the dependency that is missing ("libasound.so.2: cannot open
    # shared object file") -- and for every file that exists but will not load
    # (wrong architecture, a missing dependency). For the remaining bare names
    # it would only repeat "not found" once per name, so they are listed once.
    searched = []
    errors = []
    for name in _all_candidates():
        try:
            lib = ctypes.CDLL(name)
        except OSError as exc:
            if not errors or os.path.isfile(name):
                errors.append(f"{name}: {exc}")
            else:
                searched.append(name)
            continue

        lib.espeak_Initialize.restype = ctypes.c_int
        lib.espeak_SetVoiceByName.restype = ctypes.c_int
        lib.espeak_SetVoiceByName.argtypes = [ctypes.c_char_p]
        lib.espeak_TextToPhonemes.restype = ctypes.c_char_p
        lib.espeak_TextToPhonemes.argtypes = [
            ctypes.POINTER(ctypes.c_void_p), ctypes.c_int, ctypes.c_int
        ]

        # A NULL data path makes espeak-ng find its own installation.
        if lib.espeak_Initialize(_AUDIO_OUTPUT_SYNCHRONOUS, 0, None, 0) <= 0:
            errors.append(f"{name}: espeak_Initialize failed")
            continue

        _lib = lib
        _initialized = True
        return _lib

    details = list(errors)
    if searched:
        details.append(f"also looked for {', '.join(searched)}")
    raise PhonemizerError(
        "espeak-ng was not found, so text cannot be converted to phonemes. "
        f"To use a local voice, {install_hint()}. "
        f"({'; '.join(details) or 'no candidates'})",
        kind="not_installed",
    )


def is_available() -> bool:
    """Return whether espeak-ng can be loaded, without raising."""
    with _lock:
        try:
            _load_library()
            return True
        except PhonemizerError:
            return False


def availability_problem() -> str:
    """Return "" when espeak-ng is usable, else an actionable message."""
    with _lock:
        try:
            _load_library()
            return ""
        except PhonemizerError as exc:
            return str(exc)


# Terminators a Piper voice has phoneme ids for. Anything else is dropped
# rather than guessed at.
_TERMINATORS = ".,;:?!"


def _trailing_terminator(text: str) -> str:
    # Closing quotes and brackets may follow the terminator ('vamos!"'); a
    # letter or digit means the clause ended without one.
    for char in reversed(text):
        if char in _TERMINATORS:
            return char
        if char.isalnum():
            break
    return ""


def _terminator_in(span: str, read_ahead: bool = True) -> str:
    """Return the punctuation that ended the clause espeak read over *span*.

    espeak reads one character into the *next* clause before it stops, so the
    span it advanced over ends with that clause's first character: for
    "Olá, tudo bem? Isto." the spans are 'Olá, t', 'udo bem? I' and 'sto.'
    (measured against espeak-ng 1.51 for pt-br and en-us). Read from the very
    end, the comma and the question mark are hidden behind that letter, so a
    question lost its intonation. When the end carries no terminator, the
    read-ahead character is set aside and the end is read again. The last
    clause of a text has nothing to read ahead into (*read_ahead* is False),
    so "valor: 5" keeps ending without a terminator.
    """
    text = span.rstrip()
    found = _trailing_terminator(text)
    if found or not text or not read_ahead:
        return found
    return _trailing_terminator(text[:-1].rstrip())


def phonemize(text: str, voice: str) -> list[Clause]:
    """Convert *text* into IPA clauses using espeak's *voice* (e.g. ``pt-br``).

    Raises ``PhonemizerError`` when espeak-ng is missing or rejects the voice.
    """
    global _current_voice

    content = str(text or "").strip()
    if not content:
        return []

    with _lock:
        lib = _load_library()

        voice_name = str(voice or "").strip() or "en-us"
        if voice_name != _current_voice:
            if lib.espeak_SetVoiceByName(voice_name.encode("utf-8")) != 0:
                raise PhonemizerError(
                    f"espeak-ng does not have a voice named '{voice_name}'."
                )
            _current_voice = voice_name

        raw = content.encode("utf-8")
        buffer = ctypes.create_string_buffer(raw)
        base = ctypes.addressof(buffer)
        pointer = ctypes.c_void_p(base)

        clauses: list[Clause] = []
        offset = 0
        # A clause that yields no phonemes still advances the pointer, so the
        # loop is bounded by the text length rather than by producing output.
        while pointer.value:
            result = lib.espeak_TextToPhonemes(
                ctypes.byref(pointer), _CHARS_UTF8, _PHONEMES_IPA
            )
            read_ahead = bool(pointer.value)
            next_offset = (pointer.value - base) if read_ahead else len(raw)
            span = raw[offset:next_offset].decode("utf-8", "replace")
            offset = next_offset

            if result is None:
                break
            phonemes = result.decode("utf-8", "replace").strip()
            if phonemes:
                clauses.append(Clause(
                    phonemes=phonemes, terminator=_terminator_in(span, read_ahead)
                ))

        return clauses
