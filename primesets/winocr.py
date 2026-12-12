"""The letter recogniser that is a part of Windows (Windows.Media.Ocr), called from inside the app.

No program is started and no file is written: a picture goes to the recogniser as a block of
pixels, the words come back with their places.  Nothing leaves the computer -- the recogniser
works offline and needs no account; it reads the languages whose recognition pack is installed
in Windows (Settings -> Time & language -> Language & region).

The calls are plain COM through ctypes.  The interface ids and the order of the methods are those
of the Windows SDK headers (windows.media.ocr.h, windows.graphics.imaging.h,
windows.security.cryptography.h, windows.globalization.h); such interfaces never change once
shipped.  Everything runs on one thread of its own, so no COM pointer ever crosses threads.
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Tuple

WINDOWS = sys.platform == "win32"
CALL_TIMEOUT = 60.0                 # one page is read in a fraction of a second; this is for a stuck system
BGRA8 = 87                          # Windows.Graphics.Imaging.BitmapPixelFormat.Bgra8

# (text, x, y, width, height) of one word, in the pixels of the picture
Word = Tuple[str, float, float, float, float]


class OcrError(Exception):
    """The recogniser could not be used; `code` says why: unavailable | language | failed."""

    def __init__(self, message: str, code: str = "failed"):
        super().__init__(message)
        self.code = code


class _Guid(ctypes.Structure):
    _fields_ = [("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16), ("d3", ctypes.c_uint16), ("d4", ctypes.c_ubyte * 8)]


class _Rect(ctypes.Structure):
    _fields_ = [("x", ctypes.c_float), ("y", ctypes.c_float), ("w", ctypes.c_float), ("h", ctypes.c_float)]


def _guid(text: str) -> _Guid:
    u = uuid.UUID(text)
    g = _Guid()
    g.d1, g.d2, g.d3 = u.time_low, u.time_mid, u.time_hi_version
    for i, b in enumerate(u.bytes[8:]):
        g.d4[i] = b
    return g


IID_OCR_STATICS = "5bffa85a-3384-3540-9940-699120d428a8"        # IOcrEngineStatics
IID_LANGUAGE_FACTORY = "9b0252ac-0c27-44f8-b792-9793fb66c63e"   # ILanguageFactory
IID_BITMAP_STATICS = "df0385db-672f-4a9d-806e-c2442f343e86"     # ISoftwareBitmapStatics
IID_BUFFER_STATICS = "320b7e22-3cb0-4cdf-8663-1d28910065eb"     # ICryptographicBufferStatics
IID_ASYNC_INFO = "00000036-0000-0000-c000-000000000046"         # IAsyncInfo

_lock = threading.Lock()
_pool: Optional[ThreadPoolExecutor] = None
_state: Dict[str, Any] = {}          # lives on the recogniser's thread: the dll, the factories, the engines


def _hr(code: int) -> str:
    return f"0x{code & 0xFFFFFFFF:08X}"


def _check(code: int, what: str) -> None:
    if code < 0:
        raise OcrError(f"{what}: {_hr(code)}")


def _method(ptr: ctypes.c_void_p, index: int, *argtypes: Any) -> Callable[..., int]:
    """The method number `index` of the interface `ptr` points at (0-2 IUnknown, 3-5 IInspectable)."""
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtable[index])


def _release(ptr: Optional[ctypes.c_void_p]) -> None:
    if ptr is not None and ptr.value:
        _method(ptr, 2)(ptr)
        ptr.value = None


class _Scope:
    """COM pointers taken inside a `with` block are given back at its end, whatever happens."""

    def __init__(self) -> None:
        self.held: List[ctypes.c_void_p] = []

    def new(self) -> ctypes.c_void_p:
        ptr = ctypes.c_void_p()
        self.held.append(ptr)
        return ptr

    def __enter__(self) -> "_Scope":
        return self

    def __exit__(self, *exc: Any) -> None:
        for ptr in reversed(self.held):
            try:
                _release(ptr)
            except Exception:  # a failed release must not hide the real error
                pass


def _dll() -> Any:
    if "dll" not in _state:
        if not WINDOWS:
            raise OcrError("the recogniser of Windows exists only in Windows", "unavailable")
        try:
            dll = ctypes.WinDLL("combase.dll")
        except OSError as exc:
            raise OcrError(f"combase.dll: {exc}", "unavailable")
        dll.RoInitialize.argtypes = [ctypes.c_int]
        dll.RoInitialize.restype = ctypes.c_long
        dll.RoGetActivationFactory.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Guid), ctypes.POINTER(ctypes.c_void_p)]
        dll.RoGetActivationFactory.restype = ctypes.c_long
        dll.WindowsCreateString.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
        dll.WindowsCreateString.restype = ctypes.c_long
        dll.WindowsDeleteString.argtypes = [ctypes.c_void_p]
        dll.WindowsDeleteString.restype = ctypes.c_long
        dll.WindowsGetStringRawBuffer.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        dll.WindowsGetStringRawBuffer.restype = ctypes.c_void_p
        code = dll.RoInitialize(1)                       # a multithreaded apartment; "already initialised" is fine
        if code < 0 and (code & 0xFFFFFFFF) != 0x80010106:     # RPC_E_CHANGED_MODE: COM is up in another mode, usable all the same
            raise OcrError(f"RoInitialize: {_hr(code)}", "unavailable")
        _state["dll"] = dll
    return _state["dll"]


class _HString:
    def __init__(self, text: str):
        self.text = text
        self.handle = ctypes.c_void_p()

    def __enter__(self) -> ctypes.c_void_p:
        _check(_dll().WindowsCreateString(self.text, len(self.text), ctypes.byref(self.handle)), "WindowsCreateString")
        return self.handle

    def __exit__(self, *exc: Any) -> None:
        _dll().WindowsDeleteString(self.handle)


def _text(handle: ctypes.c_void_p) -> str:
    """The text of a string the system handed out; the string is given back."""
    dll = _dll()
    try:
        length = ctypes.c_uint32()
        address = dll.WindowsGetStringRawBuffer(handle, ctypes.byref(length))
        return ctypes.wstring_at(address, length.value) if address and length.value else ""
    finally:
        dll.WindowsDeleteString(handle)


def _factory(name: str, iid: str) -> ctypes.c_void_p:
    """The statics of a system class; kept for the life of the recogniser's thread."""
    key = "factory:" + name
    if key not in _state:
        ptr = ctypes.c_void_p()
        with _HString(name) as hname:
            code = _dll().RoGetActivationFactory(hname, ctypes.byref(_guid(iid)), ctypes.byref(ptr))
        if code < 0 or not ptr.value:
            raise OcrError(f"{name}: {_hr(code)}", "unavailable")
        _state[key] = ptr
    return _state[key]


def _vector(view: ctypes.c_void_p, scope: _Scope) -> List[ctypes.c_void_p]:
    """The elements of an IVectorView (GetAt is method 6, get_Size method 7)."""
    size = ctypes.c_uint32()
    _check(_method(view, 7, ctypes.POINTER(ctypes.c_uint32))(view, ctypes.byref(size)), "IVectorView.Size")
    out = []
    get_at = _method(view, 6, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p))
    for i in range(size.value):
        item = scope.new()
        _check(get_at(view, i, ctypes.byref(item)), "IVectorView.GetAt")
        out.append(item)
    return out


def _languages() -> List[str]:
    statics = _factory("Windows.Media.Ocr.OcrEngine", IID_OCR_STATICS)
    with _Scope() as scope:
        view = scope.new()
        _check(_method(statics, 7, ctypes.POINTER(ctypes.c_void_p))(statics, ctypes.byref(view)), "AvailableRecognizerLanguages")
        tags = []
        for lang in _vector(view, scope):
            handle = ctypes.c_void_p()
            _check(_method(lang, 6, ctypes.POINTER(ctypes.c_void_p))(lang, ctypes.byref(handle)), "Language.LanguageTag")
            tags.append(_text(handle))
        return tags


def _max_side() -> int:
    statics = _factory("Windows.Media.Ocr.OcrEngine", IID_OCR_STATICS)
    value = ctypes.c_uint32()
    _check(_method(statics, 6, ctypes.POINTER(ctypes.c_uint32))(statics, ctypes.byref(value)), "MaxImageDimension")
    return int(value.value)


def _engine(tag: str) -> ctypes.c_void_p:
    key = "engine:" + tag
    if key not in _state:
        statics = _factory("Windows.Media.Ocr.OcrEngine", IID_OCR_STATICS)
        factory = _factory("Windows.Globalization.Language", IID_LANGUAGE_FACTORY)
        with _Scope() as scope:
            language = scope.new()
            with _HString(tag) as htag:
                _check(_method(factory, 6, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(factory, htag, ctypes.byref(language)),
                       "Language")
            engine = ctypes.c_void_p()
            code = _method(statics, 9, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(statics, language, ctypes.byref(engine))
            if code < 0 or not engine.value:
                raise OcrError(f"no recogniser for the language {tag}", "language")
            _state[key] = engine
    return _state[key]


def _wait(operation: ctypes.c_void_p, scope: _Scope) -> None:
    """Until an asynchronous operation of the system is over (IAsyncInfo: get_Status is method 7)."""
    info = scope.new()
    _check(_method(operation, 0, ctypes.POINTER(_Guid), ctypes.POINTER(ctypes.c_void_p))(
        operation, ctypes.byref(_guid(IID_ASYNC_INFO)), ctypes.byref(info)), "IAsyncInfo")
    get_status = _method(info, 7, ctypes.POINTER(ctypes.c_int))
    status = ctypes.c_int()
    deadline = time.monotonic() + CALL_TIMEOUT
    pause = 0.001
    while True:
        _check(get_status(info, ctypes.byref(status)), "AsyncStatus")
        if status.value != 0:                            # 0 started, 1 completed, 2 cancelled, 3 error
            break
        if time.monotonic() > deadline:
            raise OcrError("the recogniser did not answer in time")
        time.sleep(pause)
        pause = min(0.01, pause * 1.5)
    if status.value != 1:
        error = ctypes.c_long()
        _method(info, 8, ctypes.POINTER(ctypes.c_long))(info, ctypes.byref(error))
        raise OcrError(f"the recogniser failed: {_hr(error.value)}")


def _read(gray: bytes, width: int, height: int, tag: str) -> List[List[Word]]:
    count = width * height
    if width <= 0 or height <= 0 or len(gray) != count:
        raise OcrError("the picture and its size do not agree")
    if max(width, height) > _max_side():
        raise OcrError("the picture is larger than the recogniser takes")
    engine = _engine(tag)
    pixels = bytearray(count * 4)                        # grey -> blue, green, red, opaque
    pixels[0::4] = gray
    pixels[1::4] = gray
    pixels[2::4] = gray
    pixels[3::4] = b"\xff" * count
    with _Scope() as scope:
        buffers = _factory("Windows.Security.Cryptography.CryptographicBuffer", IID_BUFFER_STATICS)
        buffer = scope.new()
        raw = (ctypes.c_ubyte * len(pixels)).from_buffer(pixels)
        _check(_method(buffers, 9, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
            buffers, len(pixels), ctypes.addressof(raw), ctypes.byref(buffer)), "CreateFromByteArray")
        del raw
        bitmaps = _factory("Windows.Graphics.Imaging.SoftwareBitmap", IID_BITMAP_STATICS)
        bitmap = scope.new()
        _check(_method(bitmaps, 9, ctypes.c_void_p, ctypes.c_int, ctypes.c_int32, ctypes.c_int32, ctypes.POINTER(ctypes.c_void_p))(
            bitmaps, buffer, BGRA8, width, height, ctypes.byref(bitmap)), "CreateCopyFromBuffer")
        operation = scope.new()
        _check(_method(engine, 6, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(engine, bitmap, ctypes.byref(operation)),
               "RecognizeAsync")
        _wait(operation, scope)
        result = scope.new()
        _check(_method(operation, 8, ctypes.POINTER(ctypes.c_void_p))(operation, ctypes.byref(result)), "GetResults")
        lines_view = scope.new()
        _check(_method(result, 6, ctypes.POINTER(ctypes.c_void_p))(result, ctypes.byref(lines_view)), "OcrResult.Lines")
        out: List[List[Word]] = []
        for line in _vector(lines_view, scope):
            words_view = scope.new()
            _check(_method(line, 6, ctypes.POINTER(ctypes.c_void_p))(line, ctypes.byref(words_view)), "OcrLine.Words")
            words: List[Word] = []
            for word in _vector(words_view, scope):
                rect = _Rect()
                _check(_method(word, 6, ctypes.POINTER(_Rect))(word, ctypes.byref(rect)), "OcrWord.BoundingRect")
                handle = ctypes.c_void_p()
                _check(_method(word, 7, ctypes.POINTER(ctypes.c_void_p))(word, ctypes.byref(handle)), "OcrWord.Text")
                words.append((_text(handle), rect.x, rect.y, rect.w, rect.h))
            out.append(words)
        return out


def _run(job: Callable[..., Any], *args: Any) -> Any:
    """Do the job on the recogniser's own thread and hand back what it returned (or raised)."""
    global _pool
    if not WINDOWS:
        raise OcrError("the recogniser of Windows exists only in Windows", "unavailable")
    with _lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="winocr")
        pool = _pool
    try:
        return pool.submit(job, *args).result()
    except OcrError:
        raise
    except OSError as exc:                               # an access violation inside a system call and the like
        raise OcrError(f"the recogniser of Windows failed: {exc}")


# --------------------------------------------------------------------------- what the app calls
def languages() -> List[str]:
    """The language tags the recogniser of this Windows can read ("ru", "en-US", ...); [] when it cannot be used."""
    try:
        return list(_run(_languages))
    except OcrError:
        return []


def pick(lang: str, installed: Optional[List[str]] = None) -> Optional[str]:
    """The installed recogniser for a language of the app ("ru", "en", "de", "fr", "pl", "zh"), or None.

    Any regional kind of the language will do ("en-GB" reads English as well as "en-US"); for Chinese
    only the simplified script, which is what the game uses.
    """
    lang = (lang or "").lower()
    tags = languages() if installed is None else installed
    exact = [t for t in tags if t.lower() == lang]
    if exact:
        return exact[0]
    for tag in tags:
        parts = tag.lower().split("-")
        if parts[0] != lang:
            continue
        if lang == "zh" and not ({"hans", "cn", "sg"} & set(parts[1:])):
            continue
        return tag
    return None


def read(gray: bytes, width: int, height: int, tag: str) -> List[List[Word]]:
    """Read a grey picture (one byte a pixel, rows from the top): the lines of text, each a list of words.

    A word is (text, x, y, width, height) in the pixels of the picture.  Raises OcrError.
    """
    return _run(_read, bytes(gray), int(width), int(height), tag)
