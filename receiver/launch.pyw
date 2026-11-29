"""launch.pyw - starts Den-Dev Live with no black console window.

The "Den-Dev Live" shortcut runs:  python\\pythonw.exe app\\launch.pyw
(pythonw.exe is signed by the Python Software Foundation, so Windows
Smart App Control allows it - an unsigned home-made .exe is blocked.)

What it does:
  * only one copy at a time (two copies would fight over the phone)
  * everything the program prints goes to  logs\\last-run.txt
  * if the program stops with an error, a small message offers to open the log
"""
import ctypes
import os
import runpy
import subprocess
import sys
import time
import traceback

TITLE = "Den-Dev Live"
HERE = os.path.dirname(os.path.abspath(__file__))
user32 = ctypes.windll.user32
MB_OK, MB_YESNO, MB_ICONERROR, MB_ICONINFO, IDYES = 0x0, 0x4, 0x10, 0x40, 6


def message(text, flags):
    return user32.MessageBoxW(None, text, TITLE, flags)


def main():
    # One copy only. The mutex lives until this process ends.
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "DenDevLive.Laptop.Once")
    if ctypes.windll.kernel32.GetLastError() == 183:          # ERROR_ALREADY_EXISTS
        message("Den-Dev Live is already running.\nLook for its window on the taskbar.", MB_OK | MB_ICONINFO)
        return

    # Log file next to the "app" folder (portable) or inside receiver\ (development).
    root = os.path.dirname(HERE) if os.path.isdir(os.path.join(os.path.dirname(HERE), "python")) else HERE
    logs = os.path.join(root, "logs")
    os.makedirs(logs, exist_ok=True)
    log_path = os.path.join(logs, "last-run.txt")
    log = open(log_path, "w", encoding="utf-8", errors="replace", buffering=1)
    sys.stdout = sys.stderr = log
    print(f"Den-Dev Live started {time.strftime('%Y-%m-%d %H:%M:%S')}", flush=True)

    os.chdir(HERE)
    sys.path.insert(0, HERE)
    sys.argv = [os.path.join(HERE, "mirror.py")]
    sys._dendev_launch = True          # mirror.py: the launcher's own lock is not "another copy"
    failed = False
    try:
        runpy.run_path(sys.argv[0], run_name="__main__")
    except SystemExit as e:
        failed = e.code not in (None, 0)
    except Exception:
        traceback.print_exc()
        failed = True
    log.flush()

    if failed:
        r = message("Den-Dev Live stopped with an error.\n\n"
                    "Run \"1 - SETUP (first time).bat\" to check this PC.\n\n"
                    "Open the log now? (Send it if you need help.)", MB_YESNO | MB_ICONERROR)
        if r == IDYES:
            subprocess.Popen(["notepad.exe", log_path])
    del mutex


if __name__ == "__main__":
    main()
