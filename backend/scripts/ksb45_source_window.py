"""Temporary Windows read sharing: preserve source bytes without changing ACLs."""
import ctypes
from ctypes import wintypes
import os


class SourceWindow:
    def __init__(self, paths):
        self.paths=sorted({os.path.abspath(path) for path in paths})
        self.handles=[]

    def __enter__(self):
        if os.name!='nt':
            raise RuntimeError('This source-window guard requires Windows sharing semantics')
        self.kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        self.kernel.CreateFileW.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,
            wintypes.LPVOID,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
        self.kernel.CreateFileW.restype=wintypes.HANDLE
        self.kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        self.kernel.CloseHandle.restype=wintypes.BOOL
        try:
            for path in self.paths:
                # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING. Existing readers
                # remain compatible; write/delete handles cannot coexist.
                handle=self.kernel.CreateFileW(path,0x80000000,1,None,3,0x80,None)
                if handle==wintypes.HANDLE(-1).value:
                    raise OSError(ctypes.get_last_error(),'Source window unavailable',path)
                self.handles.append(handle)
            return self
        except BaseException:
            self.__exit__(None,None,None)
            raise

    def __exit__(self,*args):
        for handle in reversed(self.handles):
            self.kernel.CloseHandle(handle)
        self.handles=[]
