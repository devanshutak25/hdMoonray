# SPDX-License-Identifier: Apache-2.0
"""A Windows job object, without Maya: tests/run.py has it too."""

import ctypes
from ctypes import wintypes

_kernel32 = ctypes.WinDLL('kernel32')
_kernel32.CreateJobObjectW.argtypes = ctypes.c_void_p, wintypes.LPCWSTR
_kernel32.CreateJobObjectW.restype = wintypes.HANDLE
_kernel32.SetInformationJobObject.argtypes = wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD
_kernel32.AssignProcessToJobObject.argtypes = wintypes.HANDLE, wintypes.HANDLE
_kernel32.TerminateJobObject.argtypes = wintypes.HANDLE, wintypes.UINT


class Job:
    """Processes added to it, with all that they start afterwards. kill_on_close: they end with this process, even if it
    is killed."""

    def __init__(self, kill_on_close=False):
        self.handle = _kernel32.CreateJobObjectW(None, None)
        if kill_on_close:
            limits = (ctypes.c_uint64 * 18)()  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION, its LimitFlags at byte 16
            limits[2] = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            _kernel32.SetInformationJobObject(self.handle, 9, limits, ctypes.sizeof(limits))

    def add(self, process):
        """process: a subprocess.Popen."""
        _kernel32.AssignProcessToJobObject(self.handle, int(process._handle))

    def stop(self):
        _kernel32.TerminateJobObject(self.handle, 1)
