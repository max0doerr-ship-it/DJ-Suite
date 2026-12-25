# TEMPORARY: how late does macOS wake a sleeping Python thread on this machine?
import ctypes, sys, threading, time
def measure(label, before=None):
    out = []
    def run():
        if before: print("  setup:", before())
        ev = threading.Event()
        for _ in range(500):
            t = time.perf_counter(); ev.wait(0.008); out.append((time.perf_counter() - t - 0.008) * 1000)
    th = threading.Thread(target=run); th.start(); th.join(); out.sort()
    print(f"{label}: median {out[250]:.2f} ms, 95% {out[475]:.2f}, 99% {out[495]:.2f}, worst {out[-1]:.2f}", flush=True)
lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
def realtime():
    class TB(ctypes.Structure): _fields_ = [("n", ctypes.c_uint32), ("d", ctypes.c_uint32)]
    tb = TB(); lib.mach_timebase_info(ctypes.byref(tb)); ms = 1_000_000 * tb.d / tb.n
    class P(ctypes.Structure): _fields_ = [("period", ctypes.c_uint32), ("computation", ctypes.c_uint32), ("constraint", ctypes.c_uint32), ("preemptible", ctypes.c_int)]
    p = P(0, int(2 * ms), int(5 * ms), 1); lib.pthread_mach_thread_np.argtypes = [ctypes.c_void_p]; lib.pthread_self.restype = ctypes.c_void_p
    return lib.thread_policy_set(lib.pthread_mach_thread_np(lib.pthread_self()), 2, ctypes.byref(p), 4)
def interactive():
    return lib.pthread_set_qos_class_self_np(0x21, 0)
for _ in range(2):
    measure("plain"); measure("user-interactive", interactive); measure("realtime", realtime)
from Foundation import NSProcessInfo
a = NSProcessInfo.processInfo().beginActivityWithOptions_reason_(0x00EFFFFF | 0xFF00000000, "t")
for _ in range(2):
    measure("activity, plain"); measure("activity, realtime", realtime)
