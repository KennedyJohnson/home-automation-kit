#!/usr/bin/env python3
"""Mild RTX 3070 tune at boot: power limit and memory clock offset, set through NVIDIA's NVML library.

Works on Wayland (nvidia-settings overclocking only works on X11). Needs root.
  sudo gpu/gpu-tune.py            apply the values below
  sudo gpu/gpu-tune.py reset      back to stock (240 W, no offsets)
  gpu/gpu-tune.py show            print current values (no root needed)
A reboot also undoes everything unless gpu-tune.service runs this at boot.
"""
import ctypes as C
import sys

POWER_W = 250          # stock 240, card max 250
MEM_OFFSET_MHZ = 1000  # NVML/nvidia-settings units = 2x MSI Afterburner's (+1000 here is +500 there)
CORE_OFFSET_MHZ = 0    # barely helps local AI; left stock

nvml = C.CDLL("libnvidia-ml.so.1")


def check(rc, what):
    if rc != 0:
        nvml.nvmlErrorString.restype = C.c_char_p
        sys.exit(f"{what} failed: {nvml.nvmlErrorString(rc).decode()} (run with sudo?)")


def show(h):
    mem, core, mw = C.c_int(), C.c_int(), C.c_uint()
    nvml.nvmlDeviceGetMemClkVfOffset(h, C.byref(mem))
    nvml.nvmlDeviceGetGpcClkVfOffset(h, C.byref(core))
    nvml.nvmlDeviceGetPowerManagementLimit(h, C.byref(mw))
    print(f"power limit {mw.value / 1000:.0f} W, memory offset {mem.value:+d} MHz, core offset {core.value:+d} MHz")


def main():
    check(nvml.nvmlInit_v2(), "nvmlInit")
    h = C.c_void_p()
    check(nvml.nvmlDeviceGetHandleByIndex_v2(0, C.byref(h)), "get GPU")
    mode = sys.argv[1] if len(sys.argv) > 1 else "apply"
    if mode != "show":
        power, mem, core = (240, 0, 0) if mode == "reset" else (POWER_W, MEM_OFFSET_MHZ, CORE_OFFSET_MHZ)
        check(nvml.nvmlDeviceSetPowerManagementLimit(h, C.c_uint(power * 1000)), "power limit")
        check(nvml.nvmlDeviceSetMemClkVfOffset(h, C.c_int(mem)), "memory offset")
        check(nvml.nvmlDeviceSetGpcClkVfOffset(h, C.c_int(core)), "core offset")
    show(h)


main()
