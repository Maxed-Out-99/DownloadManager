"""Publish download progress to the Windows taskbar from Tk's UI thread."""

import ctypes
from ctypes import wintypes
import sys
from uuid import UUID


HRESULT = ctypes.c_long
TBPF_NOPROGRESS = 0
TBPF_INDETERMINATE = 1
WM_NCDESTROY = 0x0082


class _TaskbarList:
    def __init__(self):
        self._ole32 = ctypes.WinDLL("ole32")
        coinitialize = self._ole32.CoInitializeEx
        coinitialize.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        coinitialize.restype = HRESULT
        self._ole32.CoUninitialize.argtypes = []
        self._ole32.CoUninitialize.restype = None
        create = self._ole32.CoCreateInstance
        guid = ctypes.c_byte * 16
        create.argtypes = [ctypes.POINTER(guid), ctypes.c_void_p, wintypes.DWORD,
                           ctypes.POINTER(guid), ctypes.POINTER(ctypes.c_void_p)]
        create.restype = HRESULT

        clsid = guid.from_buffer_copy(UUID("56fdf344-fd6d-11d0-958a-006097c9a090").bytes_le)
        iid = guid.from_buffer_copy(UUID("ea1afb91-9e28-4b86-90e9-9e9f8a5eefaf").bytes_le)
        self._interface = ctypes.c_void_p()
        if coinitialize(None, 2) < 0:  # COINIT_APARTMENTTHREADED
            raise OSError("Unable to initialize COM for taskbar progress")

        if create(clsid, None, 1, iid, ctypes.byref(self._interface)) < 0:  # CLSCTX_INPROC_SERVER
            self._ole32.CoUninitialize()
            raise OSError("Unable to create ITaskbarList3")

        vtable = ctypes.cast(self._interface, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]

        def method(index, result, *args):
            return ctypes.WINFUNCTYPE(result, ctypes.c_void_p, *args)(vtable[index])

        # IUnknown::Release, ITaskbarList::HrInit, and the two ITaskbarList3 progress methods.
        self._release = method(2, wintypes.ULONG)
        init = method(3, HRESULT)
        self._set_value = method(9, HRESULT, wintypes.HWND, ctypes.c_uint64, ctypes.c_uint64)
        self._set_state = method(10, HRESULT, wintypes.HWND, wintypes.DWORD)
        if init(self._interface) < 0:
            self.close()
            raise OSError("Unable to initialize ITaskbarList3")

    def update(self, hwnd, completed, total):
        if total:
            return self._set_value(self._interface, hwnd, completed, total) >= 0
        state = TBPF_INDETERMINATE if total is None else TBPF_NOPROGRESS
        return self._set_state(self._interface, hwnd, state) >= 0

    def close(self):
        self._release(self._interface)
        self._ole32.CoUninitialize()


class TaskbarProgress:
    def __init__(self, window):
        self._window = window
        self._hwnd = None
        self._ready = False
        self._taskbar = None
        self._last_update = None
        self._map_binding = None
        if sys.platform != "win32":
            return

        try:
            self._setup_native()
        except (AttributeError, OSError):
            return
        if self._button_created:
            self._attach()
            self._map_binding = window.bind("<Map>", self._on_map, add="+")

    def _setup_native(self):
        user32 = ctypes.WinDLL("user32")
        register_message = user32.RegisterWindowMessageW
        register_message.argtypes = [wintypes.LPCWSTR]
        register_message.restype = wintypes.UINT
        self._button_created = register_message("TaskbarButtonCreated")

        comctl32 = ctypes.WinDLL("comctl32")
        args = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
        subclass_proc = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, *args,
                                           ctypes.c_size_t, ctypes.c_size_t)
        self._callback = subclass_proc(self._window_proc)
        self._subclass_id = id(self)
        self._add_subclass = comctl32.SetWindowSubclass
        self._add_subclass.argtypes = [wintypes.HWND, subclass_proc,
                                      ctypes.c_size_t, ctypes.c_size_t]
        self._add_subclass.restype = wintypes.BOOL
        self._remove_subclass = comctl32.RemoveWindowSubclass
        self._remove_subclass.argtypes = [wintypes.HWND, subclass_proc, ctypes.c_size_t]
        self._remove_subclass.restype = wintypes.BOOL
        self._def_subclass = comctl32.DefSubclassProc
        self._def_subclass.argtypes = args
        self._def_subclass.restype = ctypes.c_ssize_t

    def _attach(self):
        # Tk's outer window owns the taskbar button. Before the outer window
        # exists, wm_frame() returns the same inner handle as winfo_id().
        hwnd = int(self._window.wm_frame(), 0)
        if hwnd != self._window.winfo_id() and hwnd != self._hwnd:
            if self._add_subclass(hwnd, self._callback, self._subclass_id, 0):
                self._hwnd = hwnd

    def _on_map(self, event):
        if event.widget is self._window and self._hwnd is None:
            self._attach()

    def _window_proc(self, hwnd, message, wparam, lparam, subclass_id, _data):
        if message == self._button_created:
            # Explorer sends this again when it recreates the taskbar button.
            self._ready = True
            self._last_update = (0, 0)
        elif message == WM_NCDESTROY:
            self._remove_subclass(hwnd, self._callback, subclass_id)
            self._hwnd = None
            self._ready = False
        return self._def_subclass(hwnd, message, wparam, lparam)

    def update(self, completed, total):
        """Set byte progress, or use None for an unknown total and 0 to clear."""
        if not self._ready:
            return
        progress = (completed if total else 0, total)
        if progress == self._last_update:
            return
        if self._taskbar is None:
            try:
                self._taskbar = _TaskbarList()
            except (AttributeError, OSError):
                return
        if self._taskbar.update(self._hwnd, *progress):
            self._last_update = progress

    def close(self):
        if self._map_binding:
            self._window.unbind("<Map>", self._map_binding)
            self._map_binding = None
        if self._hwnd:
            self._remove_subclass(self._hwnd, self._callback, self._subclass_id)
            self._hwnd = None
        self._ready = False
        if self._taskbar is not None:
            self._taskbar.close()
            self._taskbar = None
