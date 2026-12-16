#!/usr/bin/env python3
"""PC compute stats in the system tray: CPU, RAM, GPU, VRAM by task, top CPU/RAM tasks.

Left-click the tray icon for a popup with live meters and per-task usage. The icon
itself is three small bars: blue CPU, green RAM, orange GPU.

Needs: sudo apt install python3-pyside6.qtwidgets python3-psutil
Starts at login from ~/.config/autostart/stats-tray.desktop. --selftest prints a snapshot and exits.
"""
import ctypes as C
import os
import sys
import time

FRIENDLY = {
    "t3code": "T3 Code",
    "t3": "T3 Code",
    "brave": "Brave",
    "brave-browser": "Brave",
    "strata": "Strata",
    "strata-host": "Strata",
    "kwin_wayland": "KWin",
    "plasmashell": "Plasma",
    "Xwayland": "Xwayland",
    "opencode": "OpenCode",
    "konsole": "Konsole",
    "dolphin": "Dolphin",
    "code": "VS Code",
    "discord": "Discord",
    "steam": "Steam",
    "eden": "Eden",
}


def friendly(name):
    return FRIENDLY.get(name, name or "?")


def fmt_bytes(n):
    if n >= 1 << 30:
        return f"{n / (1 << 30):.2f} GB"
    if n >= 1 << 20:
        return f"{n / (1 << 20):.0f} MB"
    if n >= 1 << 10:
        return f"{n / 1024:.0f} KB"
    return f"{n} B"


def read_uptime_times(values):
    values = [int(x) for x in values]
    # user nice system idle iowait irq softirq steal (guest is already in user)
    total = sum(values[:8])
    idle = values[3] + (values[4] if len(values) > 4 else 0)
    return total, idle


def read_cpu_times():
    total = None
    cores = []
    try:
        with open("/proc/stat", encoding="ascii") as f:
            for line in f:
                if not line.startswith("cpu"):
                    break
                parts = line.split()
                if parts[0] == "cpu":
                    total = read_uptime_times(parts[1:])
                else:
                    cores.append(read_uptime_times(parts[1:]))
    except OSError:
        pass
    return total, cores


def pct_between(prev, cur):
    if not prev or not cur:
        return 0.0
    dt = cur[0] - prev[0]
    if dt <= 0:
        return 0.0
    return max(0.0, min(100.0, 100.0 * (dt - (cur[1] - prev[1])) / dt))


def read_meminfo():
    vals = {}
    try:
        with open("/proc/meminfo", encoding="ascii") as f:
            for line in f:
                k, _, rest = line.partition(":")
                vals[k] = int(rest.split()[0]) * 1024
    except (OSError, ValueError):
        pass
    total = vals.get("MemTotal", 0)
    avail = vals.get("MemAvailable", vals.get("MemFree", 0))
    swap_total = vals.get("SwapTotal", 0)
    swap_free = vals.get("SwapFree", 0)
    return {
        "ram_total": total,
        "ram_used": max(0, total - avail),
        "swap_total": swap_total,
        "swap_used": max(0, swap_total - swap_free),
    }


def read_load():
    try:
        with open("/proc/loadavg", encoding="ascii") as f:
            p = f.read().split()
        return float(p[0]), float(p[1]), float(p[2])
    except (OSError, ValueError, IndexError):
        return 0.0, 0.0, 0.0


def read_cpu_temp():
    try:
        for hw in sorted(os.listdir("/sys/class/hwmon")):
            base = "/sys/class/hwmon/" + hw
            try:
                name = open(base + "/name", encoding="ascii").read().strip()
            except OSError:
                continue
            if name == "k10temp":
                for fn in ("temp1_input", "temp3_input"):
                    try:
                        t = int(open(base + "/" + fn, encoding="ascii").read())
                        if t > 0:
                            return t / 1000.0
                    except (OSError, ValueError):
                        pass
    except OSError:
        pass
    for path in ("/sys/class/thermal/thermal_zone0/temp",):
        try:
            t = int(open(path, encoding="ascii").read())
            if t > 0:
                return t / 1000.0
        except (OSError, ValueError):
            pass
    return None


class _Mem(C.Structure):
    _fields_ = [("total", C.c_ulonglong), ("free", C.c_ulonglong), ("used", C.c_ulonglong)]


class _Util(C.Structure):
    _fields_ = [("gpu", C.c_uint), ("memory", C.c_uint)]


class _ProcV3(C.Structure):
    _fields_ = [
        ("pid", C.c_uint),
        ("usedGpuMemory", C.c_ulonglong),
        ("gpuInstanceId", C.c_uint),
        ("computeInstanceId", C.c_uint),
    ]


class _ProcV1(C.Structure):
    _fields_ = [("pid", C.c_uint), ("usedGpuMemory", C.c_ulonglong)]


class GpuReader:
    """NVML through ctypes: no nvidia-smi spawn and per-process VRAM is fast."""

    def __init__(self):
        self.lib = None
        self.handle = None
        self.name = "GPU"
        self._procs = []
        try:
            lib = C.CDLL("libnvidia-ml.so.1")
            lib.nvmlInit_v2.restype = C.c_int
            if lib.nvmlInit_v2() != 0:
                return
            handle = C.c_void_p()
            lib.nvmlDeviceGetHandleByIndex_v2.argtypes = [C.c_uint, C.POINTER(C.c_void_p)]
            lib.nvmlDeviceGetHandleByIndex_v2.restype = C.c_int
            if lib.nvmlDeviceGetHandleByIndex_v2(0, C.byref(handle)) != 0:
                return
            self.lib = lib
            self.handle = handle
            buf = C.create_string_buffer(96)
            lib.nvmlDeviceGetName.argtypes = [C.c_void_p, C.c_char_p, C.c_uint]
            lib.nvmlDeviceGetName.restype = C.c_int
            if lib.nvmlDeviceGetName(handle, buf, 96) == 0:
                self.name = buf.value.decode("utf-8", "replace")
            for symbol, struct in (
                ("nvmlDeviceGetComputeRunningProcesses_v3", _ProcV3),
                ("nvmlDeviceGetGraphicsRunningProcesses_v3", _ProcV3),
                ("nvmlDeviceGetComputeRunningProcesses_v2", _ProcV3),
                ("nvmlDeviceGetGraphicsRunningProcesses_v2", _ProcV3),
                ("nvmlDeviceGetComputeRunningProcesses", _ProcV1),
                ("nvmlDeviceGetGraphicsRunningProcesses", _ProcV1),
            ):
                fn = getattr(lib, symbol, None)
                if fn is not None:
                    self._procs.append((fn, struct))
        except (OSError, AttributeError):
            self.lib = None

    def read(self):
        if self.lib is None:
            return None
        lib, h = self.lib, self.handle
        try:
            mem = _Mem()
            util = _Util()
            temp = C.c_uint()
            power = C.c_uint()
            limit = C.c_uint()
            lib.nvmlDeviceGetMemoryInfo.argtypes = [C.c_void_p, C.POINTER(_Mem)]
            lib.nvmlDeviceGetMemoryInfo.restype = C.c_int
            lib.nvmlDeviceGetUtilizationRates.argtypes = [C.c_void_p, C.POINTER(_Util)]
            lib.nvmlDeviceGetUtilizationRates.restype = C.c_int
            lib.nvmlDeviceGetTemperature.argtypes = [C.c_void_p, C.c_uint, C.POINTER(C.c_uint)]
            lib.nvmlDeviceGetTemperature.restype = C.c_int
            lib.nvmlDeviceGetPowerUsage.argtypes = [C.c_void_p, C.POINTER(C.c_uint)]
            lib.nvmlDeviceGetPowerUsage.restype = C.c_int
            lib.nvmlDeviceGetPowerManagementLimit.argtypes = [C.c_void_p, C.POINTER(C.c_uint)]
            lib.nvmlDeviceGetPowerManagementLimit.restype = C.c_int
            if lib.nvmlDeviceGetMemoryInfo(h, C.byref(mem)) != 0:
                return None
            lib.nvmlDeviceGetUtilizationRates(h, C.byref(util))
            lib.nvmlDeviceGetTemperature(h, 0, C.byref(temp))
            lib.nvmlDeviceGetPowerUsage(h, C.byref(power))
            has_limit = lib.nvmlDeviceGetPowerManagementLimit(h, C.byref(limit)) == 0
            pids = {}
            for fn, struct in self._procs:
                fn.argtypes = [C.c_void_p, C.POINTER(C.c_uint), C.POINTER(struct)]
                fn.restype = C.c_int
                n = C.c_uint(256)
                arr = (struct * 256)()
                if fn(h, C.byref(n), arr) != 0:
                    continue
                for i in range(min(n.value, 256)):
                    entry = arr[i]
                    used = int(entry.usedGpuMemory)
                    if used <= 0 or used >= (1 << 40):
                        continue
                    pids[entry.pid] = max(pids.get(entry.pid, 0), used)
            return {
                "name": self.name,
                "util": float(util.gpu),
                "mem_util": float(util.memory),
                "vram_used": int(mem.used),
                "vram_total": int(mem.total),
                "temp": int(temp.value),
                "power": power.value / 1000.0,
                "power_limit": limit.value / 1000.0 if has_limit else None,
                "pids": pids,
            }
        except (OSError, AttributeError, ValueError):
            return None


class Collector:
    def __init__(self):
        self.prev_cpu = None
        self.prev_cores = []
        self.prev_procs = {}
        self.prev_proc_t = None
        self.cpu_count = os.cpu_count() or 1
        self.gpu = GpuReader()
        self.proc_names = {}

    def _proc_name(self, pid):
        now = time.monotonic()
        hit = self.proc_names.get(pid)
        if hit and now - hit[0] < 30:
            return hit[1]
        raw = ""
        try:
            with open(f"/proc/{pid}/comm", encoding="utf-8", errors="replace") as f:
                raw = f.read().strip()
        except OSError:
            pass
        if not raw:
            try:
                import psutil
                raw = psutil.Process(pid).name()
            except Exception:
                raw = f"pid {pid}"
        name = friendly(raw)
        self.proc_names[pid] = (now, name)
        return name

    def sample(self, include_tasks=True):
        now = time.monotonic()
        out = {}
        cur_cpu, cur_cores = read_cpu_times()
        out["cpu"] = pct_between(self.prev_cpu, cur_cpu)
        out["cores"] = [pct_between(self.prev_cores[i], cur)
                        for i, cur in enumerate(cur_cores) if i < len(self.prev_cores)]
        self.prev_cpu, self.prev_cores = cur_cpu, cur_cores
        out["load"] = read_load()
        out["cpu_temp"] = read_cpu_temp()
        out.update(read_meminfo())

        gpu = self.gpu.read()
        out["gpu"] = gpu
        vram_by = {}
        if gpu:
            for pid, used in gpu["pids"].items():
                name = self._proc_name(pid)
                vram_by[name] = vram_by.get(name, 0) + used
            whole = sum(gpu["pids"].values())
            other = gpu["vram_used"] - whole
            if other > 96 << 20:
                # NVIDIA's per-process list omits memory reserved by the driver/firmware
                # and display/desktop surfaces, so that gap is one "Driver / display" row.
                vram_by["Driver / display"] = other
        out["vram_tasks"] = sorted(vram_by.items(), key=lambda kv: -kv[1])

        cpu_by = {}
        ram_by = {}
        cur_procs = {}
        if include_tasks:
            try:
                import psutil
                dt = now - self.prev_proc_t if self.prev_proc_t else 0
                for p in psutil.process_iter(["pid", "name", "memory_info", "cpu_times"]):
                    try:
                        pid = p.info["pid"]
                        mem = p.info["memory_info"]
                        ct = p.info["cpu_times"]
                        if mem is None or ct is None:
                            continue
                        name = friendly(p.info["name"] or "")
                        ram_by[name] = ram_by.get(name, 0) + mem.rss
                        ctot = ct.user + ct.system
                        cur_procs[pid] = ctot
                        if dt > 0 and pid in self.prev_procs:
                            delta = max(0.0, ctot - self.prev_procs[pid])
                            cpu_by[name] = cpu_by.get(name, 0) + 100.0 * delta / dt / self.cpu_count
                    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                        continue
            except Exception:
                pass
        out["cpu_tasks"] = sorted(cpu_by.items(), key=lambda kv: -kv[1])
        out["ram_tasks"] = sorted(ram_by.items(), key=lambda kv: -kv[1])
        self.prev_procs = cur_procs
        self.prev_proc_t = now
        out["ts"] = time.time()
        return out


def tooltip_text(st):
    g = st.get("gpu")
    lines = [f"CPU {st['cpu']:.0f}%" + (f"  {st['cpu_temp']:.0f}°C" if st.get("cpu_temp") else "")]
    lines.append(f"RAM {fmt_bytes(st['ram_used'])} / {fmt_bytes(st['ram_total'])}")
    if g:
        lines.append(f"GPU {g['util']:.0f}%  {g['temp']}°C  {g['power']:.0f} W")
        pct = 100.0 * g["vram_used"] / g["vram_total"] if g["vram_total"] else 0
        lines.append(f"VRAM {fmt_bytes(g['vram_used'])} / {fmt_bytes(g['vram_total'])} ({pct:.0f}%)")
        top = st.get("vram_tasks", [])[:3]
        if top:
            lines.append("VRAM: " + ", ".join(f"{n} {fmt_bytes(b)}" for n, b in top))
    else:
        lines.append("GPU: unavailable")
    return "\n".join(lines)


def make_icon_pixmap(st, size=64):
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QPainter, QPixmap

    px = QPixmap(size, size)
    px.setDevicePixelRatio(size / 32)
    px.fill(Qt.transparent)
    p = QPainter(px)
    p.setRenderHint(QPainter.Antialiasing)
    g = st.get("gpu")
    vals = [
        min(1.0, max(0.0, st.get("cpu", 0) / 100.0)),
        min(1.0, max(0.0, st.get("ram_used", 0) / st.get("ram_total", 1) if st.get("ram_total") else 0)),
        min(1.0, max(0.0, (g["util"] / 100.0) if g else 0.0)),
    ]
    colors = [QColor(90, 169, 255), QColor(74, 208, 122), QColor(255, 179, 64)]
    track = QColor(255, 255, 255, 55)
    x, w, h = 4.0, 24.0, 5.0
    for i, (frac, color) in enumerate(zip(vals, colors)):
        y = 5.0 + i * 8.5
        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(x, y, w, h), h / 2, h / 2)
        if frac > 0:
            p.setBrush(color)
            p.drawRoundedRect(QRectF(x, y, max(h, w * frac), h), h / 2, h / 2)
    p.end()
    return px


def main():
    if "--selftest" in sys.argv:
        c = Collector()
        c.sample()
        time.sleep(0.6)
        st = c.sample()
        print(tooltip_text(st))
        if st["vram_tasks"]:
            print("VRAM tasks:", ", ".join(f"{n} {fmt_bytes(b)}" for n, b in st["vram_tasks"][:8]))
        print("CPU tasks:", ", ".join(f"{n} {v:.1f}%" for n, v in st["cpu_tasks"][:5]))
        print("RAM tasks:", ", ".join(f"{n} {fmt_bytes(b)}" for n, b in st["ram_tasks"][:5]))
        return

    from PySide6.QtCore import QPoint, QRectF, Qt, QTimer
    from PySide6.QtGui import QColor, QFont, QFontMetrics, QCursor, QIcon, QPainter, QPen, QPixmap
    from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget

    BG = QColor(24, 25, 30, 248)
    BORDER = QColor(255, 255, 255, 34)
    TEXT = QColor(240, 241, 245)
    MUTED = QColor(165, 168, 180)
    TRACK = QColor(255, 255, 255, 26)
    CPU_C = QColor(90, 169, 255)
    RAM_C = QColor(74, 208, 122)
    GPU_C = QColor(255, 179, 64)
    VRAM_C = QColor(177, 136, 255)
    HOT_C = QColor(255, 107, 107)

    class StatsPanel(QWidget):
        W, H = 420, 660
        M = 16

        def __init__(self):
            super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
            self.setAttribute(Qt.WA_TranslucentBackground)
            self.setFixedSize(self.W, self.H)
            self.st = None
            self.setWindowTitle("PC Stats")

        def keyPressEvent(self, e):
            if e.key() == Qt.Key_Escape:
                self.hide()
            else:
                super().keyPressEvent(e)

        def mousePressEvent(self, e):
            if e.button() == Qt.LeftButton:
                self.hide()

        def _font(self, px, bold=False):
            f = QFont()
            f.setPixelSize(px)
            if bold:
                f.setWeight(QFont.Bold)
            return f

        def _bar(self, g, x, y, w, h, frac, color):
            from PySide6.QtGui import QPainterPath
            frac = max(0.0, min(1.0, frac))
            path = QPainterPath()
            path.addRoundedRect(QRectF(x, y, w, h), h / 2, h / 2)
            g.fillPath(path, TRACK)
            if frac > 0:
                g.save()
                g.setClipPath(path)
                g.fillRect(QRectF(x, y, max(h, w * frac), h), color)
                g.restore()

        def paintEvent(self, event):
            from PySide6.QtGui import QPainterPath
            st = self.st
            g = QPainter(self)
            g.setRenderHint(QPainter.Antialiasing)
            outer = QPainterPath()
            outer.addRoundedRect(QRectF(1, 1, self.W - 2, self.H - 2), 12, 12)
            g.fillPath(outer, BG)
            g.setPen(QPen(BORDER, 1))
            g.setBrush(Qt.NoBrush)
            g.drawPath(outer)

            M, CW = self.M, self.W - 2 * self.M
            y = M
            g.setFont(self._font(13, True))
            g.setPen(TEXT)
            g.drawText(QRectF(M, y, CW * 0.7, 18), Qt.AlignLeft | Qt.AlignVCenter, "PC STATS")
            g.setFont(self._font(10))
            g.setPen(MUTED)
            g.drawText(QRectF(M + CW * 0.5, y, CW * 0.5, 18), Qt.AlignRight | Qt.AlignVCenter, "live")
            y += 28

            if st is None:
                g.setFont(self._font(12))
                g.setPen(MUTED)
                g.drawText(QRectF(M, y, CW, 30), Qt.AlignLeft | Qt.AlignVCenter, "Reading system stats…")
                g.end()
                return

            gpu = st.get("gpu")
            # main meters: label, right text, bar
            def meter(title, subtitle, frac, color, extra=None):
                nonlocal y
                g.setFont(self._font(12, True))
                g.setPen(TEXT)
                g.drawText(QRectF(M, y, 70, 18), Qt.AlignLeft | Qt.AlignVCenter, title)
                g.setFont(self._font(11))
                g.setPen(MUTED)
                g.drawText(QRectF(M + 70, y, CW - 70, 18), Qt.AlignRight | Qt.AlignVCenter, subtitle)
                y += 19
                self._bar(g, M, y, CW, 9, frac, color)
                y += 14
                if extra:
                    extra(M, y, CW, 14)
                    y += 18
                else:
                    y += 6

            cpu = st["cpu"]
            t = st.get("cpu_temp")
            load = st["load"][0]
            cpu_sub = f"{cpu:.0f}%" + (f"  ·  {t:.0f}°C" if t else "") + f"  ·  load {load:.2f}"
            def cores_bar(x, yy, w, h):
                cores = st.get("cores") or []
                if not cores:
                    return
                gap = 3
                bw = (w - gap * (len(cores) - 1)) / len(cores)
                for i, c in enumerate(cores):
                    self._bar(g, x + i * (bw + gap), yy, bw, 5, c / 100.0, CPU_C)
            meter("CPU", cpu_sub, cpu / 100.0, CPU_C, cores_bar)

            ram_frac = st["ram_used"] / st["ram_total"] if st["ram_total"] else 0
            meter("RAM", f"{st['ram_used'] / (1 << 30):.1f} / {st['ram_total'] / (1 << 30):.1f} GB  ·  {ram_frac * 100:.0f}%",
                  ram_frac, RAM_C)

            if gpu:
                meter("GPU", f"{gpu['util']:.0f}%  ·  {gpu['temp']}°C  ·  {gpu['power']:.0f} W",
                      gpu["util"] / 100.0, GPU_C)
                vfrac = gpu["vram_used"] / gpu["vram_total"] if gpu["vram_total"] else 0
                meter("VRAM", f"{gpu['vram_used'] / (1 << 30):.1f} / {gpu['vram_total'] / (1 << 30):.1f} GB  ·  {vfrac * 100:.0f}%",
                      vfrac, HOT_C if vfrac >= 0.9 else VRAM_C)
            else:
                meter("GPU", "unavailable", 0, GPU_C)
                meter("VRAM", "unavailable", 0, VRAM_C)

            y += 2
            # task sections
            def section(title, items, total, color, fmt, max_rows=5):
                nonlocal y
                g.setFont(self._font(10, True))
                g.setPen(MUTED)
                g.drawText(QRectF(M, y, CW, 16), Qt.AlignLeft | Qt.AlignVCenter, title)
                y += 20
                fm = QFontMetrics(self._font(11))
                for name, val in items[:max_rows]:
                    name_txt = fm.elidedText(name, Qt.ElideRight, CW - 120)
                    g.setFont(self._font(11))
                    g.setPen(TEXT)
                    g.drawText(QRectF(M, y, CW - 110, 17), Qt.AlignLeft | Qt.AlignVCenter, name_txt)
                    g.setPen(MUTED)
                    g.drawText(QRectF(M + CW - 110, y, 110, 17), Qt.AlignRight | Qt.AlignVCenter, fmt(val))
                    self._bar(g, M, y + 17, CW, 2.5, min(1.0, val / total) if total else 0, color)
                    y += 21
                y += 4

            if gpu:
                total = gpu["vram_total"] or 1
                section("VRAM BY TASK", st["vram_tasks"], total, VRAM_C, fmt_bytes, max_rows=6)
                vtotal = gpu["vram_used"] or 1
                # keep row heights fixed even when there are fewer entries
                if len(st["vram_tasks"]) < 6:
                    y += (6 - len(st["vram_tasks"])) * 21
            else:
                section("VRAM BY TASK", [], 1, VRAM_C, fmt_bytes, max_rows=6)
            section("TOP CPU", [(n, v) for n, v in st["cpu_tasks"]], 100.0, CPU_C, lambda v: f"{v:.1f}%")
            section("TOP RAM", st["ram_tasks"], max(1, st["ram_total"]), RAM_C, fmt_bytes)
            g.end()

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("PC stats tray")
    collector = Collector()
    panel = StatsPanel()
    state = {"st": None, "icon": None}

    tray = QSystemTrayIcon()
    menu = QMenu()
    menu.addAction("Show stats", lambda: toggle_panel())
    menu.addSeparator()
    menu.addAction("Quit", app.quit)
    tray.setContextMenu(menu)

    def refresh():
        visible = panel.isVisible()
        # Process scanning (psutil) and the per-task lists are only needed while the
        # popup is open; the tray icon and tooltip use the cheap /proc + NVML sample.
        st = collector.sample(include_tasks=visible)
        state["st"] = st
        tip = tooltip_text(st)
        if tip != state.get("tip"):
            state["tip"] = tip
            tray.setToolTip(tip)
        g = st.get("gpu")
        ram_pct = 100.0 * st["ram_used"] / st["ram_total"] if st["ram_total"] else 0.0
        icon_key = (int(st["cpu"] // 5), int(ram_pct // 5),
                    int(g["util"] // 5) if g else -1)
        if icon_key != state.get("icon_key"):
            state["icon_key"] = icon_key
            tray.setIcon(QIcon(make_icon_pixmap(st)))
        if visible:
            panel.st = st
            panel.update()

    def toggle_panel():
        if panel.isVisible():
            panel.hide()
            return
        if state["st"] is None:
            refresh()
        panel.st = state["st"]
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        geo = screen.availableGeometry()
        x = max(geo.left() + 8, min(geo.right() - panel.W - 8, geo.right() - panel.W - 8))
        y = max(geo.top() + 8, geo.bottom() - panel.H - 8)
        panel.move(QPoint(x, y))
        panel.show()
        panel.raise_()
        panel.activateWindow()
        refresh()

    tray.activated.connect(lambda reason: toggle_panel()
                           if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick) else None)
    refresh()
    tray.show()
    timer = QTimer()
    timer.timeout.connect(refresh)
    timer.start(2000)
    if "--show" in sys.argv:
        QTimer.singleShot(600, toggle_panel)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
