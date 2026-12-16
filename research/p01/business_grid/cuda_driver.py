"""Windows 下的可选 NVRTC 后端。只编译同目录的审计内核，不改变显卡设置。"""

import ctypes as ct
import os
from pathlib import Path

from .settings import OUT, require

Int = ct.c_int
Ptr = ct.c_void_p
Size = ct.c_size_t
Str = ct.c_char_p


def checked(rc, operation):
    if rc:
        raise RuntimeError(f"{operation} failed ({rc})")


class Device:
    def __init__(self):
        dll = next((OUT / "runtime").glob("nvidia/cuda_nvrtc/bin/nvrtc64_*_0.dll"))
        self.loader = os.add_dll_directory(str(dll.parent))
        self.builtins = ct.WinDLL(str(next(dll.parent.glob("nvrtc-builtins64_*.dll"))))
        self.rtc = ct.WinDLL(str(dll))
        self.driver = ct.WinDLL("nvcuda.dll")
        self.call("cuInit", 0)
        self.ctx = Ptr()
        self.call("cuDevicePrimaryCtxRetain", ct.byref(self.ctx), 0)
        self.call("cuCtxSetCurrent", self.ctx)
        self.module = Ptr()
        self.buffers = []
        major, minor = Int(), Int()
        self.call("cuDeviceGetAttribute", ct.byref(major), 75, 0)
        self.call("cuDeviceGetAttribute", ct.byref(minor), 76, 0)
        self.arch = f"compute_{major.value}{minor.value}"
        self.compile(Path(__file__).with_name("cross.cu").read_bytes())

    def call(self, name, *args):
        checked(getattr(self.driver, name)(*args), name)

    def compile(self, source):
        p = Ptr()
        rtc = self.rtc
        checked(
            rtc.nvrtcCreateProgram(ct.byref(p), source, b"cross.cu", 0, None, None),
            "create program",
        )
        options = [
            b"--std=c++17",
            b"--fmad=false",
            ("--gpu-architecture=" + self.arch).encode(),
        ]
        result = rtc.nvrtcCompileProgram(
            p, len(options), (Str * len(options))(*options)
        )
        size = Size()
        if result:
            rtc.nvrtcGetProgramLogSize(p, ct.byref(size))
            msg = ct.create_string_buffer(size.value)
            rtc.nvrtcGetProgramLog(p, msg)
            raise RuntimeError(msg.value.decode())
        checked(rtc.nvrtcGetPTXSize(p, ct.byref(size)), "PTX size")
        data = ct.create_string_buffer(size.value)
        checked(rtc.nvrtcGetPTX(p, data), "PTX")
        checked(rtc.nvrtcDestroyProgram(ct.byref(p)), "destroy program")
        self.call("cuModuleLoadData", ct.byref(self.module), data)
        self.fn = {}

    def alloc(self, nbytes):
        ptr = Ptr()
        self.call("cuMemAlloc_v2", ct.byref(ptr), Size(nbytes))
        self.buffers.append(ptr)
        return ptr

    def put(self, array, ptr=None):
        require(array.flags.c_contiguous, "GPU 输入须连续")
        if ptr is None:
            ptr = self.alloc(array.nbytes)
        self.call("cuMemcpyHtoD_v2", ptr, Ptr(array.ctypes.data), Size(array.nbytes))
        return ptr

    def get(self, array, ptr):
        require(array.flags.c_contiguous, "GPU 输出须连续")
        self.call("cuMemcpyDtoH_v2", Ptr(array.ctypes.data), ptr, Size(array.nbytes))
        return array

    def run(self, name, blocks, threads, *args):
        if name not in self.fn:
            f = Ptr()
            self.call("cuModuleGetFunction", ct.byref(f), self.module, name.encode())
            self.fn[name] = f
        arr = [x if isinstance(x, Ptr) else Int(int(x)) for x in args]
        params = (Ptr * len(arr))(*(ct.addressof(v) for v in arr))
        self.call(
            "cuLaunchKernel", self.fn[name], *blocks, *threads, 0, None, params, None
        )

    def release(self):
        self.call("cuCtxSynchronize")
        while self.buffers:
            self.call("cuMemFree_v2", self.buffers.pop())

    def close(self):
        self.release()
        self.call("cuModuleUnload", self.module)
        self.call("cuDevicePrimaryCtxRelease_v2", 0)
        self.loader.close()
