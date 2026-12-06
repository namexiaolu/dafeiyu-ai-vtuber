"""Give the broadcaster process a window for OBS process audio capture."""

import errno
from pathlib import Path


def acquire_broadcaster_lock():
    """Keep the returned file open for the lifetime of the broadcaster."""
    import msvcrt

    lock_path = Path(__file__).resolve().parents[1] / "out" / "songroom" / "broadcaster.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock = lock_path.open("a+b")
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError as error:
        lock.close()
        if error.errno != errno.EACCES:
            raise
        return None
    return lock


def show_obs_audio_window(logger):
    try:
        import tkinter as tk
    except ImportError:
        logger.warning("OBS 音频采集窗口无法打开：当前 Python 缺少 Tk。")
        return

    try:
        window = tk.Tk()
        window.title("大肥鱼主播音频")
        window.resizable(False, False)
        tk.Label(window, text="大肥鱼主播音频", padx=32, pady=20).pack()
        window.protocol("WM_DELETE_WINDOW", window.iconify)
        window.mainloop()
    except tk.TclError as error:
        logger.warning(f"OBS 音频采集窗口无法打开：{error}")
