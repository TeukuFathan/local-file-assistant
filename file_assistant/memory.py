"""Best-effort Windows memory snapshot. Never sent to a model."""
import ctypes as ct
from dataclasses import dataclass

GIB = 1 << 30


@dataclass(frozen=True)
class Memory:
    ram: int | None
    commit: int | None
    gpu: int | None

    @property
    def prefer_lightweight(self):
        # Advisory only. GPU budgets may include shared RAM, so never add them.
        return ((self.commit is not None and self.commit < 2 * GIB)
                or (self.ram is not None and self.ram < 8 * GIB
                    and (self.gpu is None or self.gpu < 6 * GIB)))

    def summary(self):
        def size(value):
            return "unknown" if value is None else f"{value / GIB:.1f} GiB"
        return (f"Available RAM: {size(self.ram)} | GPU budget remaining: {size(self.gpu)}"
                f" | Available commit: {size(self.commit)}")


def _system_memory():
    class MemoryStatus(ct.Structure):
        _fields_ = [("length", ct.c_uint32), ("load", ct.c_uint32),
                    ("total", ct.c_uint64), ("available", ct.c_uint64),
                    ("limit", ct.c_uint64), ("commit_left", ct.c_uint64),
                    ("virtual", ct.c_uint64 * 3)]

    status = MemoryStatus(ct.sizeof(MemoryStatus))
    if ct.WinDLL("kernel32").GlobalMemoryStatusEx(ct.byref(status)):
        return status.available, status.commit_left
    return None, None


def _gpu_budget():
    """Largest local Windows adapter budget remaining for this process, not free VRAM."""
    # Windows SDK d3dkmthk.h. Each adapter returned by EnumAdapters2 must be closed.
    class Adapter(ct.Structure):
        _fields_ = [("handle", ct.c_uint32), ("luid", ct.c_uint32 * 2),
                    ("sources", ct.c_uint32), ("precise", ct.c_int32)]

    class Adapters(ct.Structure):
        _fields_ = [("count", ct.c_uint32), ("items", ct.POINTER(Adapter))]

    class VideoMemory(ct.Structure):
        _fields_ = [("process", ct.c_void_p), ("adapter", ct.c_uint32),
                    ("segment", ct.c_uint32), ("budget", ct.c_uint64),
                    ("usage", ct.c_uint64), ("reservation", ct.c_uint64),
                    ("reservable", ct.c_uint64), ("index", ct.c_uint32)]

    gdi = ct.WinDLL("gdi32")
    query, close = gdi.D3DKMTQueryVideoMemoryInfo, gdi.D3DKMTCloseAdapter
    data = Adapters()
    if gdi.D3DKMTEnumAdapters2(ct.byref(data)) or not 0 < data.count <= 64:
        return None
    items = (Adapter * data.count)()
    data.items = items
    if gdi.D3DKMTEnumAdapters2(ct.byref(data)):
        return None
    budgets = []
    try:
        for adapter in items[:data.count]:
            info = VideoMemory(None, adapter.handle, 0)  # current process, local segment
            if query(ct.byref(info)) == 0 and info.budget:
                budgets.append(max(0, info.budget - info.usage))
    finally:
        for adapter in items[:data.count]:
            close(ct.byref(ct.c_uint32(adapter.handle)))
    return max(budgets, default=None)


def available_memory():
    # Unsupported drivers or restricted Windows sessions must not block local inference.
    try:
        ram, commit = _system_memory()
    except (AttributeError, OSError):
        ram = commit = None
    try:
        gpu = _gpu_budget()
    except (AttributeError, OSError):
        gpu = None
    return Memory(ram, commit, gpu)
