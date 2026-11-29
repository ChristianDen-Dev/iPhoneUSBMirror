"""sitecustomize.py - lets "Den-Dev Live.exe" start the app by itself.

"Den-Dev Live.exe" (in the "1 - LAPTOP" folder) is an exact copy of the signed
python\\pythonw.exe, only renamed. The signature stays valid, so Windows Smart
App Control lets it run (a home-made, unsigned .exe is blocked).

Python imports this file automatically at start-up. If the program is
"Den-Dev Live.exe" and was started with no extra arguments, it opens the
mirror (launch.pyw) and quits when the mirror closes. For every other Python
run (python.exe, SETUP, the build tools) it does nothing.
"""
import os
import sys

EXE_NAME = "den-dev live.exe"


def _start():
    exe = os.path.basename(sys.executable or "").lower()
    if exe != EXE_NAME or len(getattr(sys, "orig_argv", [])) > 1:
        return
    here = os.path.dirname(os.path.abspath(__file__))           # ...\1 - LAPTOP\app
    root = os.path.dirname(here)
    import site
    # the libraries' own .pth files (pywin32) - normal Python does this for python\Lib\site-packages
    site.addsitedir(os.path.join(root, "python", "Lib", "site-packages"))
    import runpy
    code = 0
    try:
        runpy.run_path(os.path.join(here, "launch.pyw"), run_name="__main__")
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 0
    finally:
        try:
            sys.stdout.flush()
        except Exception:
            pass
    os._exit(code)          # done: do not fall through to Python's own start-up


_start()
