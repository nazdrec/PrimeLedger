"""The letter recogniser that travels with the program: a PaddleOCR text-line model run by ONNX Runtime.

Why it is there: the recogniser of Windows (winocr.py) is a part of the system, and it is not the
same on every computer -- the version of Windows and of its language pack decide what it reads.
This one is packed into the program, so the same screenshot is read the same way everywhere.

What it is: PP-OCRv5 "eslav" (Russian, Ukrainian, Belarusian and the Latin letters), the text-line
recognition model of PaddleOCR (Apache-2.0, https://github.com/PaddlePaddle/PaddleOCR), fine-tuned on
the captions of the game's inventory (models/.../SOURCE.txt says how); ONNX Runtime (MIT, https://onnxruntime.ai) runs it on the processor.  Only the
reading of one line of text is used: where the tiles and the lines of a caption are, localread
finds itself.  Nothing leaves the computer and nothing is downloaded: the model lies in
primesets/models, the runtime is onnxruntime.dll (inside the exe; when running from the source,
the one of the installed package "onnxruntime").

ONNX Runtime is called through its C API with ctypes, without its Python package (which would need
numpy).  The places of the functions in struct OrtApi are those of onnxruntime_c_api.h; the API is
ABI-stable: new functions are only ever added at the end, so these places hold in every later version.

The official builds of ONNX Runtime send usage events to Microsoft unless told not to (its
Privacy.md).  Both of its own switches are used: ORT_DISABLE_TELEMETRY=1 in the environment before
the library starts (no uploader, no device id for the life of the process) and DisableTelemetryEvents.
"""
from __future__ import annotations

import ctypes
import importlib.util
import logging
import math
import os
import sys
import threading
from array import array
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

log = logging.getLogger("primesets")

WINDOWS = sys.platform == "win32"
MODELS_DIR = Path(__file__).resolve().parent / "models"
# game language -> the folder of its model in MODELS_DIR
MODELS = {"ru": "eslav_PP-OCRv5_mobile_rec"}
API_VERSION = 16                    # every function used here is in OrtApi since ONNX Runtime 1.16
HEIGHT = 48                         # the model reads lines 48 pixels high...
MIN_WIDTH = 320                     # ...and at least this wide (shorter lines are padded)
PAD = 0.25                          # white margin above, below and on the sides of a line, a share of its height
THREADS = 4

# places of the functions in struct OrtApi (onnxruntime_c_api.h)
_GET_ERROR_MESSAGE = 2
_CREATE_ENV = 3
_DISABLE_TELEMETRY = 6
_CREATE_SESSION_FROM_ARRAY = 8
_RUN = 9
_CREATE_SESSION_OPTIONS = 10
_SET_GRAPH_OPTIMIZATION_LEVEL = 23
_SET_INTRA_OP_THREADS = 24
_SESSION_GET_INPUT_NAME = 36
_SESSION_GET_OUTPUT_NAME = 37
_CREATE_TENSOR_WITH_DATA = 49
_GET_TENSOR_MUTABLE_DATA = 51
_GET_DIMENSIONS_COUNT = 61
_GET_DIMENSIONS = 62
_GET_TENSOR_TYPE_AND_SHAPE = 65
_CREATE_CPU_MEMORY_INFO = 69
_ALLOCATOR_FREE = 76
_GET_DEFAULT_ALLOCATOR = 78
_RELEASE_STATUS = 93
_RELEASE_MEMORY_INFO = 94
_RELEASE_SESSION = 95
_RELEASE_VALUE = 96
_RELEASE_SHAPE_INFO = 99
_RELEASE_SESSION_OPTIONS = 100

_LOG_ERROR = 3                      # ORT_LOGGING_LEVEL_ERROR: the runtime keeps its warnings to itself
_OPTIMIZE_ALL = 99                  # ORT_ENABLE_ALL
_ARENA = 1                          # OrtArenaAllocator
_MEM_DEFAULT = 0                    # OrtMemTypeDefault
_FLOAT = 1                          # ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT

_PROTO = ctypes.WINFUNCTYPE if WINDOWS else ctypes.CFUNCTYPE
_P = ctypes.c_void_p
_PP = ctypes.POINTER(ctypes.c_void_p)
# (char, left, right, probability): one letter of a line, its place in the pixels of the line's picture
Char = Tuple[str, float, float, float]
_LUT = [v / 127.5 - 1.0 for v in range(256)]      # a pixel -> the model's input: (v / 255 - 0.5) / 0.5


class OcrError(Exception):
    """The recogniser could not be used; `code`: unavailable (no runtime) | model (no model) | failed."""

    def __init__(self, message: str, code: str = "failed"):
        super().__init__(message)
        self.code = code


# --------------------------------------------------------------------------- the runtime
def dll_path() -> Optional[Path]:
    """Where onnxruntime.dll is: next to the program inside the exe, else in the installed package."""
    if os.environ.get("PRIMESETS_ORT_DLL"):
        return Path(os.environ["PRIMESETS_ORT_DLL"])
    if getattr(sys, "frozen", False):
        found = Path(getattr(sys, "_MEIPASS", "")) / "onnxruntime.dll"
        return found if found.is_file() else None
    try:
        spec = importlib.util.find_spec("onnxruntime")      # finds the package without importing it
    except (ImportError, ValueError):
        return None
    for folder in (spec.submodule_search_locations or []) if spec else []:
        found = Path(folder) / "capi" / ("onnxruntime.dll" if WINDOWS else "libonnxruntime.so")
        if found.is_file():
            return found
    return None


class _Runtime:
    """onnxruntime.dll and the table of its functions; one for the whole process."""

    def __init__(self, path: Path):
        os.environ["ORT_DISABLE_TELEMETRY"] = "1"
        if WINDOWS:     # the variable must be in the environment of the process itself, where the library looks
            ctypes.windll.kernel32.SetEnvironmentVariableW("ORT_DISABLE_TELEMETRY", "1")
        try:
            self.dll = ctypes.WinDLL(str(path)) if WINDOWS else ctypes.CDLL(str(path))
        except OSError as exc:
            raise OcrError(f"onnxruntime could not be loaded: {exc}", "unavailable")
        base_of = self.dll.OrtGetApiBase
        base_of.restype = _P
        base_of.argtypes = []
        base = ctypes.cast(base_of(), _PP)
        get_api = _PROTO(_P, ctypes.c_uint32)(base[0])
        self.version = (_PROTO(ctypes.c_char_p)(base[1])() or b"").decode("ascii", "replace")
        api = get_api(API_VERSION)
        if not api:
            raise OcrError(f"onnxruntime {self.version} is too old", "unavailable")
        self.table = ctypes.cast(api, _PP)
        self.env = _P()
        self.check(self.fn(_CREATE_ENV, ctypes.c_int, ctypes.c_char_p, _PP)(_LOG_ERROR, b"primesets", ctypes.byref(self.env)))
        self.check(self.fn(_DISABLE_TELEMETRY, _P)(self.env))

    def fn(self, index: int, *args: Any, result: Any = _P) -> Any:
        return _PROTO(result, *args)(self.table[index])

    def check(self, status: Optional[int]) -> None:
        if not status:
            return
        message = self.fn(_GET_ERROR_MESSAGE, _P, result=ctypes.c_char_p)(status) or b""
        self.fn(_RELEASE_STATUS, _P, result=None)(status)
        raise OcrError("onnxruntime: " + message.decode("utf-8", "replace"))

    def release(self, index: int, handle: Any) -> None:
        if handle:
            self.fn(index, _P, result=None)(handle)


_runtime: Optional[_Runtime] = None
_runtime_error: Optional[OcrError] = None
_lock = threading.Lock()


def runtime() -> _Runtime:
    global _runtime, _runtime_error
    with _lock:
        if _runtime is None and _runtime_error is None:
            path = dll_path()
            try:
                if path is None or not path.is_file():
                    raise OcrError("onnxruntime is not installed", "unavailable")
                _runtime = _Runtime(path)
            except OcrError as exc:
                _runtime_error = exc
            except Exception as exc:            # a broken file, a foreign library: the program goes on without it
                _runtime_error = OcrError(f"onnxruntime could not be used: {exc}", "unavailable")
        if _runtime is None:
            raise _runtime_error or OcrError("onnxruntime is not available", "unavailable")
        return _runtime


# --------------------------------------------------------------------------- the model
def model_dir(lang: str) -> Optional[Path]:
    name = MODELS.get((lang or "").lower())
    if not name:
        return None
    folder = MODELS_DIR / name
    return folder if (folder / "inference.onnx").is_file() and (folder / "inference.yml").is_file() else None


def read_dictionary(yml: str) -> List[str]:
    """The letters of the model, in the order of its outputs, from the `character_dict` list of inference.yml.

    Only the shapes that file uses are understood: `- x`, `- 'x'` (two '' for a quote) and `- "x"`.
    """
    out: List[str] = []
    inside = False
    for line in yml.splitlines():
        if line.strip() == "character_dict:":
            inside = True
            continue
        if not inside:
            continue
        stripped = line.strip()
        if not stripped.startswith("- "):
            if stripped.startswith("-") and stripped == "-":
                continue
            break
        value = stripped[2:]
        if len(value) >= 2 and value[0] == value[-1] == "'":
            value = value[1:-1].replace("''", "'")
        elif len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1].encode("utf-8").decode("unicode_escape") if "\\" in value else value[1:-1]
        out.append(value)
    return out


class Model:
    """One recognition model: a session of ONNX Runtime and the letters of its outputs."""

    def __init__(self, folder: Path):
        rt = runtime()
        self.rt = rt
        # outputs: 0 is the CTC blank, then the letters of the dictionary, then the space
        self.chars = ["", *read_dictionary((folder / "inference.yml").read_text(encoding="utf-8")), " "]
        data = (folder / "inference.onnx").read_bytes()
        options = _P()
        rt.check(rt.fn(_CREATE_SESSION_OPTIONS, _PP)(ctypes.byref(options)))
        session = _P()
        try:
            rt.check(rt.fn(_SET_GRAPH_OPTIMIZATION_LEVEL, _P, ctypes.c_int)(options, _OPTIMIZE_ALL))
            rt.check(rt.fn(_SET_INTRA_OP_THREADS, _P, ctypes.c_int)(options, max(1, min(THREADS, os.cpu_count() or 1))))
            rt.check(rt.fn(_CREATE_SESSION_FROM_ARRAY, _P, ctypes.c_char_p, ctypes.c_size_t, _P, _PP)(
                rt.env, data, len(data), options, ctypes.byref(session)))
        finally:
            rt.release(_RELEASE_SESSION_OPTIONS, options)
        self.session = session
        self.input = self._name(_SESSION_GET_INPUT_NAME)
        self.output = self._name(_SESSION_GET_OUTPUT_NAME)
        self.memory = _P()
        rt.check(rt.fn(_CREATE_CPU_MEMORY_INFO, ctypes.c_int, ctypes.c_int, _PP)(_ARENA, _MEM_DEFAULT, ctypes.byref(self.memory)))

    def _name(self, index: int) -> bytes:
        rt = self.rt
        allocator, name = _P(), _P()
        rt.check(rt.fn(_GET_DEFAULT_ALLOCATOR, _PP)(ctypes.byref(allocator)))
        rt.check(rt.fn(index, _P, ctypes.c_size_t, _P, _PP)(self.session, 0, allocator, ctypes.byref(name)))
        try:
            return ctypes.string_at(name)
        finally:
            rt.check(rt.fn(_ALLOCATOR_FREE, _P, _P)(allocator, name))

    def run(self, data: array, shape: Tuple[int, ...]) -> Tuple[array, Tuple[int, ...]]:
        """The model's outputs for one batch of input: (the numbers, their shape)."""
        rt = self.rt
        dims = (ctypes.c_int64 * len(shape))(*shape)
        buffer = (ctypes.c_float * len(data)).from_buffer(data)
        value, result = _P(), _P()
        rt.check(rt.fn(_CREATE_TENSOR_WITH_DATA, _P, _P, ctypes.c_size_t, ctypes.POINTER(ctypes.c_int64), ctypes.c_size_t,
                       ctypes.c_int, _PP)(self.memory, ctypes.addressof(buffer), len(data) * 4, dims, len(shape), _FLOAT,
                                          ctypes.byref(value)))
        try:
            names_in = (ctypes.c_char_p * 1)(self.input)
            names_out = (ctypes.c_char_p * 1)(self.output)
            inputs = (_P * 1)(value)
            outputs = (_P * 1)()
            rt.check(rt.fn(_RUN, _P, _P, ctypes.POINTER(ctypes.c_char_p), _PP, ctypes.c_size_t,
                           ctypes.POINTER(ctypes.c_char_p), ctypes.c_size_t, _PP)(
                self.session, None, names_in, inputs, 1, names_out, 1, outputs))
            result = _P(outputs[0])
            info = _P()
            rt.check(rt.fn(_GET_TENSOR_TYPE_AND_SHAPE, _P, _PP)(result, ctypes.byref(info)))
            try:
                count = ctypes.c_size_t()
                rt.check(rt.fn(_GET_DIMENSIONS_COUNT, _P, ctypes.POINTER(ctypes.c_size_t))(info, ctypes.byref(count)))
                got = (ctypes.c_int64 * count.value)()
                rt.check(rt.fn(_GET_DIMENSIONS, _P, ctypes.POINTER(ctypes.c_int64), ctypes.c_size_t)(info, got, count.value))
            finally:
                rt.release(_RELEASE_SHAPE_INFO, info)
            out_shape = tuple(int(v) for v in got)
            pointer = _P()
            rt.check(rt.fn(_GET_TENSOR_MUTABLE_DATA, _P, _PP)(result, ctypes.byref(pointer)))
            numbers = array("f")
            numbers.frombytes(ctypes.string_at(pointer, math.prod(out_shape) * 4))
            return numbers, out_shape
        finally:
            rt.release(_RELEASE_VALUE, result)
            rt.release(_RELEASE_VALUE, value)
            del buffer


_models: Dict[str, Model] = {}
_model_errors: Dict[str, OcrError] = {}


def model(lang: str) -> Model:
    """The model for a game language, loaded once (about a third of a second)."""
    lang = (lang or "").lower()
    with _lock:
        if lang in _models:
            return _models[lang]
        if lang in _model_errors:
            raise _model_errors[lang]
    folder = model_dir(lang)
    if folder is None:
        raise OcrError(f"no recognition model for the language {lang!r}", "model")
    try:
        loaded = Model(folder)
    except OcrError as exc:
        with _lock:
            _model_errors[lang] = exc
        raise
    with _lock:
        return _models.setdefault(lang, loaded)


def available(lang: str) -> bool:
    """Can this computer read the captions of this game language with the packed model?"""
    if model_dir(lang) is None:
        return False
    try:
        runtime()
        return True
    except OcrError:
        return False


def version() -> str:
    try:
        return runtime().version
    except OcrError:
        return ""


# --------------------------------------------------------------------------- reading lines
def decode(numbers: Sequence[float], steps: int, classes: int, allowed: Sequence[int]) -> List[Tuple[int, int, float]]:
    """Greedy CTC: the letter of every step, repeats and blanks dropped -> [(class, step, probability)].

    Only the classes in `allowed` (with the blank, 0) are considered: a caption of the Russian client is
    written in Russian letters, so a Latin twin («XaDDOV» for «Харроу») is never chosen.
    """
    out: List[Tuple[int, int, float]] = []
    prev = 0
    for t in range(steps):
        row = numbers[t * classes:(t + 1) * classes]
        best = max(allowed, key=row.__getitem__)
        if best != 0 and best != prev:
            out.append((best, t, float(row[best])))
        prev = best
    return out


class Reader:
    """Reads lines of text: dark letters on white, each line one picture (Pillow, mode "L")."""

    def __init__(self, lang: str, alphabet: Optional[Iterable[str]] = None):
        self.model = model(lang)
        chars = self.model.chars
        keep: Optional[Set[str]] = set(alphabet) if alphabet else None
        self.allowed = [i for i, ch in enumerate(chars) if i == 0 or ch == " " or keep is None or ch in keep]

    def read(self, picture: Any) -> List[Char]:
        """The letters of one line with their places in the picture's pixels."""
        from PIL import Image
        w, h = picture.size
        pad = max(2, round(PAD * h))
        canvas = Image.new("L", (w + 2 * pad, h + 2 * pad), 255)
        canvas.paste(picture.convert("L"), (pad, pad))
        cw, ch = canvas.size
        rw = max(1, math.ceil(HEIGHT * cw / ch))
        width = max(MIN_WIDTH, rw)
        small = array("f", map(_LUT.__getitem__, canvas.resize((rw, HEIGHT), Image.BILINEAR).tobytes()))
        plane = array("f")
        tail = array("f", bytes(4 * (width - rw)))
        for y in range(HEIGHT):
            plane += small[y * rw:(y + 1) * rw]
            plane += tail
        data = plane * 3                                    # the same grey in all three colour channels
        numbers, shape = self.model.run(data, (1, 3, HEIGHT, width))
        if len(shape) != 3 or shape[2] != len(self.model.chars):
            raise OcrError(f"the model answered in an unknown shape {shape} ({len(self.model.chars)} letters known)", "model")
        steps, classes = shape[1], shape[2]
        # one step of the output stands for width/steps pixels of the input; its first rw pixels are the canvas
        per = (width / steps) * (cw / rw)
        letters = self.model.chars
        return [(letters[k] if k < len(letters) else "", t * per - pad, (t + 1) * per - pad, p)
                for k, t, p in decode(numbers, steps, classes, self.allowed)]


def words(chars: List[Char]) -> List[Tuple[str, float, float]]:
    """The words of a line: (text, left, right) in the pixels of its picture."""
    out: List[Tuple[str, float, float]] = []
    cur: List[Char] = []
    for item in chars + [(" ", 0.0, 0.0, 0.0)]:
        if item[0] == " ":
            if cur:
                out.append(("".join(c[0] for c in cur), cur[0][1], cur[-1][2]))
            cur = []
        elif item[0]:
            cur.append(item)
    return out
