"""Windows single-instance lock and Tk window activation, scoped to an app folder."""

import ctypes
from ctypes import wintypes
import hashlib
import os


class SingleInstance:
    def __init__(self, app_dir):
        self.is_primary = True
        self._mutex = None
        self._event = None
        if os.name != "nt":
            return

        self._kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self._user = ctypes.WinDLL("user32", use_last_error=True)
        self._kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        self._kernel.CreateMutexW.restype = wintypes.HANDLE
        self._kernel.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL,
                                              wintypes.BOOL, wintypes.LPCWSTR]
        self._kernel.CreateEventW.restype = wintypes.HANDLE
        self._kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self._kernel.SetEvent.argtypes = [wintypes.HANDLE]
        self._kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self._kernel.WaitForSingleObject.restype = wintypes.DWORD
        self._user.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
        self._user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        self._user.GetAncestor.restype = wintypes.HWND
        self._user.IsIconic.argtypes = [wintypes.HWND]
        self._user.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        self._user.SetForegroundWindow.argtypes = [wintypes.HWND]

        folder = os.path.normcase(os.path.realpath(app_dir))
        key = hashlib.sha256(os.fsencode(folder)).hexdigest()
        name = "Local\\ModelDownloadManager-" + key
        # Create the event first so even a launch during GUI startup is remembered.
        self._event = self._kernel.CreateEventW(None, False, False, name + "-activate")
        if not self._event:
            raise ctypes.WinError(ctypes.get_last_error())
        self._mutex = self._kernel.CreateMutexW(None, False, name + "-instance")
        error = ctypes.get_last_error()
        if not self._mutex:
            self.close()
            raise ctypes.WinError(error)
        self.is_primary = error != 183  # ERROR_ALREADY_EXISTS
        if not self.is_primary:
            # Pass the foreground permission from the user's new launch to the UI.
            self._user.AllowSetForegroundWindow(0xFFFFFFFF)
            if not self._kernel.SetEvent(self._event):
                error = ctypes.get_last_error()
                self.close()
                raise ctypes.WinError(error)

    def activation_requested(self):
        return bool(self._event and
                    self._kernel.WaitForSingleObject(self._event, 0) == 0)

    def watch(self, window):
        """Handle activation on Tk's own thread, including minimized windows."""
        if self.activation_requested():
            if window.state() in ("iconic", "withdrawn"):
                window.deiconify()
            window.lift()
            hwnd = self._user.GetAncestor(window.winfo_id(), 2)  # GA_ROOT
            if self._user.IsIconic(hwnd):
                self._user.ShowWindow(hwnd, 9)  # SW_RESTORE
            self._user.SetForegroundWindow(hwnd)
        window.after(100, self.watch, window)

    def close(self):
        # Windows also closes these automatically if the process crashes.
        for attr in ("_mutex", "_event"):
            handle = getattr(self, attr)
            if handle:
                self._kernel.CloseHandle(handle)
                setattr(self, attr, None)
