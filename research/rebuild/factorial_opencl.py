"""Optional Windows OpenCL 1.2 replay backend using the installed system runtime.

The GPU walks each account at float64 precision. The CPU applies the same
selection, tie-breaking and Pareto reducer as the CPU replay.
"""
import ctypes as ct

import numpy as np

from research.rebuild import extended_factorial_scan as cpu


KERNEL = """
#pragma OPENCL EXTENSION cl_khr_fp64 : enable
__kernel void evaluate(__global const ushort *next, __global const short *dep,
                       __global const double *logs, __global const ulong *pack,
                       __global double *value, __global ulong *count,
                       const int width, const int slots) {
    const int b = get_global_id(0), s = get_global_id(1);
    if (b >= width) return;
    ushort lot = next[b];
    double train = 0., valid = 0., full = 0.;
    ulong n = 0;
    while (lot) {
        const size_t k = s*(size_t)slots + lot;
        train += logs[3*k]; valid += logs[3*k+1]; full += logs[3*k+2];
        n += pack[k];
        lot = next[dep[k]*(size_t)width+b];
    }
    const size_t target = s*(size_t)(width+1) + b+1;
    value[3*target]=train; value[3*target+1]=valid; value[3*target+2]=full;
    count[target]=n;
}
"""


class Replay:
    def __init__(self, order):
        self.cl = ct.WinDLL("OpenCL.dll")
        P, U, Z = ct.c_void_p, ct.c_uint, ct.c_size_t
        Int, L = ct.c_int, ct.c_ulonglong
        self.P, self.U, self.Z = P, U, Z
        self.handles = []
        def api(name, result, *args):
            fn = getattr(self.cl, "cl" + name)
            fn.restype, fn.argtypes = result, list(args)
            setattr(self, name, fn)
        api("GetPlatformIDs", Int, U, ct.POINTER(P), ct.POINTER(U))
        api("GetDeviceIDs", Int, P, L, U, ct.POINTER(P), ct.POINTER(U))
        api("CreateContext", P, P, U, ct.POINTER(P), P, P, ct.POINTER(Int))
        api("CreateCommandQueue", P, P, P, L, ct.POINTER(Int))
        api("CreateProgramWithSource", P, P, U, ct.POINTER(ct.c_char_p), ct.POINTER(Z), ct.POINTER(Int))
        api("BuildProgram", Int, P, U, ct.POINTER(P), ct.c_char_p, P, P)
        api("GetProgramBuildInfo", Int, P, P, U, Z, P, ct.POINTER(Z))
        api("CreateKernel", P, P, ct.c_char_p, ct.POINTER(Int))
        api("CreateBuffer", P, P, L, Z, P, ct.POINTER(Int))
        api("SetKernelArg", Int, P, U, Z, P)
        api("EnqueueNDRangeKernel", Int, P, P, U, P, ct.POINTER(Z), ct.POINTER(Z), U, P, P)
        api("EnqueueReadBuffer", Int, P, P, U, Z, Z, P, U, P, P)
        for kind in ("MemObject", "Kernel", "Program", "CommandQueue", "Context"):
            api("Release" + kind, Int, P)
        p, d, err = P(), P(), Int()
        self.check(self.GetPlatformIDs(1, ct.byref(p), None))
        self.check(self.GetDeviceIDs(p, 4, 1, ct.byref(d), None))
        def create(kind, fn, *args):
            obj = fn(*args, ct.byref(err))
            self.check(err.value)
            self.handles.append((kind, obj))
            return obj
        self.context = create("Context", self.CreateContext, None, 1, ct.byref(d), None, None)
        self.q = create("CommandQueue", self.CreateCommandQueue, self.context, d, 0)
        source = ct.c_char_p(KERNEL.encode("ascii"))
        prog = create("Program", self.CreateProgramWithSource, self.context, 1, ct.byref(source), None)
        status = self.BuildProgram(prog, 1, ct.byref(d), b"", None, None)
        if status:
            buf = ct.create_string_buffer(20000)
            self.GetProgramBuildInfo(prog, d, 0x1183, len(buf), buf, None)
            raise RuntimeError(f"OpenCL build failed {status}: {buf.value!r}")
        self.kernel = create("Kernel", self.CreateKernel, prog, b"evaluate")
        if order.max() > np.iinfo(np.uint16).max:
            raise ValueError("The order ID exceeds the GPU kernel's unsigned short")
        order_t = np.ascontiguousarray(order.T, dtype=np.uint16)
        self.width = len(order)
        self.order = self.buffer(order_t, True)
        self.handles.append(("MemObject", self.order))
        self.single = np.zeros((self.width, 2), np.uint32)
        self.single[:, 0] = np.arange(1, self.width+1)

    @staticmethod
    def check(status):
        if status:
            raise RuntimeError(f"OpenCL error {status}")

    def buffer(self, x, upload):
        err = ct.c_int()
        flags = 4 | 32 if upload else 2
        obj = self.CreateBuffer(self.context, flags, x.nbytes, x.ctypes.data if upload else None,
                                ct.byref(err))
        self.check(err.value)
        return obj

    def run(self, dep, logs, packed):
        if dep.dtype != np.int16 or logs.dtype != np.float64 or packed.dtype != np.uint64:
            raise ValueError("Unexpected GPU path storage type")
        values = np.zeros((len(dep), self.width+1, 3))
        counts = np.zeros((len(dep), self.width+1), np.uint64)
        buffers = []
        try:
            for arr, upload in ((dep,True), (logs,True), (packed,True), (values,False), (counts,False)):
                buffers.append(self.buffer(np.ascontiguousarray(arr), upload))
            args = [self.P(x) for x in [self.order, *buffers]]
            args += [ct.c_int(self.width), ct.c_int(dep.shape[1])]
            for i, arg in enumerate(args):
                self.check(self.SetKernelArg(self.kernel, i, ct.sizeof(arg), ct.byref(arg)))
            size = (self.Z * 2)(self.width, len(dep))
            self.check(self.EnqueueNDRangeKernel(self.q, self.kernel, 2, None, size, None, 0, None, None))
            for buf, arr in zip(buffers[-2:], (values, counts)):
                self.check(self.EnqueueReadBuffer(self.q, buf, 1, 0, arr.nbytes, arr.ctypes.data, 0, None, None))
        finally:
            for buf in buffers:
                self.ReleaseMemObject(buf)
        return values, counts

    def __call__(self, order, dep, logs, packed, *args):
        values, counts = self.run(dep, logs, packed)
        done = np.ones(counts.shape, np.int16)
        cpu.stream(self.single, done, values, counts, *args)

    def close(self):
        while self.handles:
            kind, obj = self.handles.pop()
            getattr(self, "Release" + kind)(obj)
