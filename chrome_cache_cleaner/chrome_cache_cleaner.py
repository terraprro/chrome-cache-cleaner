import os
import json
import time
import ctypes
import shutil
import threading
import tkinter as tk
from tkinter import ttk, messagebox
from datetime import datetime, date
from pathlib import Path

APP_NAME = "Chrome Cache Cleaner"
IDLE_LIMIT = 300
CHECK_INTERVAL_MS = 5000
RETRY_COUNT = 3
RETRY_DELAY_SECONDS = 10

BASE = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "ChromeCacheCleaner"
BASE.mkdir(parents=True, exist_ok=True)
SETTINGS_FILE = BASE / "settings.json"
LOG_FILE = BASE / "ChromeCacheCleaner.log"

DEFAULT_TIMES = ["08:00", "16:00", "02:00"]
_MUTEX_HANDLE = None


def acquire_single_instance():
    """Keep the mutex handle alive for the entire application lifetime."""
    global _MUTEX_HANDLE
    if os.name != "nt":
        return True
    kernel32 = ctypes.windll.kernel32
    kernel32.SetLastError(0)
    _MUTEX_HANDLE = kernel32.CreateMutexW(None, True, "Global\\ChromeCacheCleaner_v3")
    return bool(_MUTEX_HANDLE) and kernel32.GetLastError() != 183


def log(message):
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        with open(LOG_FILE, "a", encoding="utf-8", newline="\n") as f:
            f.write(f"{stamp}  {message}\n")
    except OSError:
        pass


def valid_time(value):
    if not isinstance(value, str):
        return False
    try:
        datetime.strptime(value, "%H:%M")
        return len(value) == 5
    except ValueError:
        return False


def load_settings():
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        times = data.get("times", DEFAULT_TIMES)
        if not isinstance(times, list):
            times = DEFAULT_TIMES
        cleaned = sorted(set(t for t in times if valid_time(t)))
        return cleaned
    except Exception:
        return DEFAULT_TIMES.copy()


def save_settings(times):
    SETTINGS_FILE.write_text(
        json.dumps({"times": times}, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )


def windows_idle_seconds():
    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 0
    elapsed = (ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF
    return max(0, elapsed / 1000.0)


def chrome_profiles():
    root = Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "User Data"
    if not root.is_dir():
        return []
    profiles = []
    default = root / "Default"
    if default.is_dir():
        profiles.append(default)
    try:
        profiles += [
            p for p in root.iterdir()
            if p.is_dir() and p.name.startswith("Profile ")
        ]
    except OSError as exc:
        log(f"Не удалось прочитать список профилей Chrome: {exc}")
    return profiles


def remove_with_retries(path, details):
    """Delete one cache entry; retry failures up to three attempts."""
    for attempt in range(1, RETRY_COUNT + 1):
        try:
            if path.is_symlink() or path.is_file():
                path.unlink()
            elif path.is_dir():
                shutil.rmtree(path)
            else:
                # Entry may have disappeared between directory listing and deletion.
                return True
            if attempt > 1:
                details.append(f"Удалено после попытки {attempt}: {path}")
            return True
        except FileNotFoundError:
            return True
        except OSError as exc:
            details.append(f"Попытка {attempt}/{RETRY_COUNT}, ошибка для {path}: {exc}")
            if attempt < RETRY_COUNT:
                time.sleep(RETRY_DELAY_SECONDS)
    return False


def clear_cache():
    # Strict scope: only Cache, Code Cache and GPUCache folders.
    # Cookies, passwords, history, Local Storage, sessions and settings are not targeted.
    target_names = ("Cache", "Code Cache", "GPUCache")
    removed = 0
    skipped = 0
    details = []
    folders_found = 0

    for profile in chrome_profiles():
        for name in target_names:
            folder = profile / name
            if not folder.is_dir():
                continue
            folders_found += 1

            entries = None
            for attempt in range(1, RETRY_COUNT + 1):
                try:
                    entries = list(folder.iterdir())
                    break
                except OSError as exc:
                    details.append(
                        f"Попытка чтения {attempt}/{RETRY_COUNT}, {folder}: {exc}"
                    )
                    if attempt < RETRY_COUNT:
                        time.sleep(RETRY_DELAY_SECONDS)

            if entries is None:
                skipped += 1
                details.append(f"Пропущена папка кеша после {RETRY_COUNT} попыток: {folder}")
                continue

            for item in entries:
                if remove_with_retries(item, details):
                    removed += 1
                else:
                    skipped += 1
                    details.append(f"Окончательно пропущено после {RETRY_COUNT} попыток: {item}")

    if folders_found == 0:
        details.append("Папки кеша Chrome не найдены в стандартных профилях.")
    return removed, skipped, details


class CleanerApp:
    def __init__(self, root):
        self.root = root
        self.root.title(APP_NAME)
        self.root.geometry("500x460")
        self.root.minsize(450, 400)
        self.root.protocol("WM_DELETE_WINDOW", self.hide_window)

        self.times = load_settings()
        self.pending = False
        self.pending_label = ""
        self.cleaning = False
        self.done_slots = set()
        self.current_day = date.today()
        self.tray_icon = None
        self.tray_thread = None

        self.build_ui()
        self.start_tray()
        log("Программа v3 запущена.")
        self.tick()

    def build_ui(self):
        frame = ttk.Frame(self.root, padding=16)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text=APP_NAME + " v3", font=("Segoe UI", 17, "bold")).pack(anchor="w")
        ttk.Label(
            frame,
            text=("Удаляются только Cache, Code Cache и GPUCache. "
                  "Cookies, пароли, история, Local Storage и авторизация не затрагиваются."),
            wraplength=460
        ).pack(anchor="w", pady=(6, 14))

        ttk.Label(frame, text="Расписание (время Windows):").pack(anchor="w")
        self.time_frame = ttk.Frame(frame)
        self.time_frame.pack(fill="x", pady=5)
        self.render_times()

        addrow = ttk.Frame(frame)
        addrow.pack(fill="x", pady=(2, 10))
        ttk.Button(addrow, text="+ Добавить время", command=self.add_time).pack(side="left")
        ttk.Button(addrow, text="Сохранить расписание", command=self.save_times).pack(side="right")

        ttk.Separator(frame).pack(fill="x", pady=8)
        self.status = tk.StringVar(value="Работает в фоне. Окно можно скрыть.")
        ttk.Label(frame, textvariable=self.status, wraplength=460).pack(anchor="w", pady=8)

        ttk.Label(
            frame,
            text=("По расписанию очистка начинается после 5 минут бездействия "
                  "Windows. Заблокированные файлы повторно проверяются: до 3 попыток "
                  "с интервалом 10 секунд. Chrome не закрывается."),
            wraplength=460
        ).pack(anchor="w")

        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=14)
        ttk.Button(buttons, text="Очистить сейчас", command=self.clean_now).pack(side="left")
        ttk.Button(buttons, text="Открыть журнал", command=self.open_log).pack(side="left", padx=8)
        ttk.Button(buttons, text="Скрыть окно", command=self.hide_window).pack(side="right")

        ttk.Label(
            frame,
            text="Значок возле часов Windows: правая кнопка мыши для меню.",
            foreground="gray",
            wraplength=460
        ).pack(anchor="w", side="bottom")

    def render_times(self):
        for child in self.time_frame.winfo_children():
            child.destroy()
        self.time_vars = []
        for i, value in enumerate(self.times):
            row = ttk.Frame(self.time_frame)
            row.pack(fill="x", pady=2)
            ttk.Label(row, text=f"Время {i + 1}", width=12).pack(side="left")
            var = tk.StringVar(value=value)
            self.time_vars.append(var)
            ttk.Entry(row, textvariable=var, width=10).pack(side="left")
            ttk.Button(row, text="Удалить", command=lambda idx=i: self.remove_time(idx)).pack(side="left", padx=8)

    def add_time(self):
        if len(self.times) >= 10:
            messagebox.showwarning(APP_NAME, "Можно добавить не более 10 времён.")
            return
        self.times.append("12:00")
        self.render_times()

    def remove_time(self, index):
        self.times.pop(index)
        self.render_times()

    def save_times(self):
        values = [v.get().strip() for v in self.time_vars]
        for value in values:
            if not valid_time(value):
                messagebox.showerror(APP_NAME, f"Неверное время: {value}. Используй формат ЧЧ:ММ.")
                return
        if len(values) != len(set(values)):
            messagebox.showerror(APP_NAME, "В расписании есть повторяющееся время.")
            return
        self.times = sorted(values)
        save_settings(self.times)
        self.done_slots.clear()
        log("Расписание сохранено: " + (", ".join(self.times) if self.times else "нет запусков"))
        self.status.set("Расписание сохранено.")
        self.render_times()

    def hide_window(self):
        self.root.withdraw()

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(1200, lambda: self.root.attributes("-topmost", False))

    def open_log(self):
        if LOG_FILE.exists():
            os.startfile(str(LOG_FILE))
        else:
            messagebox.showinfo(APP_NAME, "Журнал пока пуст.")

    def start_tray(self):
        try:
            import pystray
            from PIL import Image, ImageDraw

            image = Image.new("RGBA", (64, 64), (30, 90, 160, 255))
            draw = ImageDraw.Draw(image)
            draw.rounded_rectangle((8, 8, 56, 56), radius=10, fill=(245, 248, 255, 255))
            draw.text((17, 17), "C", fill=(30, 90, 160, 255))

            menu = pystray.Menu(
                pystray.MenuItem("Открыть", lambda icon, item: self.root.after(0, self.show_window)),
                pystray.MenuItem("Очистить сейчас", lambda icon, item: self.root.after(0, self.clean_now)),
                pystray.MenuItem("Открыть журнал", lambda icon, item: self.root.after(0, self.open_log)),
                pystray.MenuItem("Выход", lambda icon, item: self.root.after(0, self.quit_app))
            )
            self.tray_icon = pystray.Icon("ChromeCacheCleaner", image, APP_NAME, menu)
            self.tray_thread = threading.Thread(target=self.tray_icon.run, daemon=True)
            self.tray_thread.start()
        except Exception as exc:
            log(f"Не удалось создать значок в трее: {exc}")

    def quit_app(self):
        log("Программа завершена пользователем.")
        try:
            if self.tray_icon:
                self.tray_icon.stop()
        except Exception:
            pass
        self.root.destroy()

    def request_clean(self, label):
        if self.pending or self.cleaning:
            return
        self.pending = True
        self.pending_label = label
        self.status.set(
            f"Плановая очистка {label}: ждём 5 минут бездействия Windows. "
            "Можно нажать «Очистить сейчас»."
        )
        log(f"Плановая очистка {label}: ожидается 5 минут бездействия.")
        self.show_window()

    def _finish_clean(self, source, result):
        removed, skipped, details = result
        self.cleaning = False
        self.pending = False
        self.pending_label = ""
        message = f"Завершено. Удалено элементов: {removed}; не удалось удалить: {skipped}."
        self.status.set(message)
        log(message)
        for detail in details:
            log("ДЕТАЛИ: " + detail)
        self.show_window()
        self.root.after(3000, self.hide_window)

    def perform_clean(self, source):
        if self.cleaning:
            return
        self.cleaning = True
        self.pending = False
        self.pending_label = ""
        self.status.set("Выполняется очистка кеша Chrome. Повторные попытки могут занять время…")
        log(f"Начата очистка ({source}). Chrome принудительно не закрывается.")

        def worker():
            try:
                result = clear_cache()
            except Exception as exc:
                result = (0, 1, [f"Непредвиденная ошибка очистки: {exc}"])
            try:
                self.root.after(0, lambda: self._finish_clean(source, result))
            except tk.TclError:
                pass

        threading.Thread(target=worker, daemon=True, name="CacheCleanupWorker").start()

    def clean_now(self):
        self.perform_clean("вручную")

    def tick(self):
        now = datetime.now()
        if now.date() != self.current_day:
            self.current_day = now.date()
            self.done_slots.clear()

        hm = now.strftime("%H:%M")
        if hm in self.times and hm not in self.done_slots and not self.pending and not self.cleaning:
            self.done_slots.add(hm)
            self.request_clean(hm)

        if self.pending and not self.cleaning:
            idle = windows_idle_seconds()
            if idle >= IDLE_LIMIT:
                self.perform_clean("по расписанию после 5 минут бездействия")
            else:
                remaining = max(0, int(IDLE_LIMIT - idle))
                self.status.set(
                    f"Ожидание: бездействие Windows {int(idle)} сек.; "
                    f"осталось {remaining} сек. Нажми «Очистить сейчас» для ручного запуска."
                )

        self.root.after(CHECK_INTERVAL_MS, self.tick)


def main():
    if os.name != "nt":
        raise SystemExit("Windows only")
    if not acquire_single_instance():
        ctypes.windll.user32.MessageBoxW(
            0,
            "Chrome Cache Cleaner уже запущен. Проверь значок возле часов Windows.",
            APP_NAME,
            0x40
        )
        return
    root = tk.Tk()
    CleanerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
