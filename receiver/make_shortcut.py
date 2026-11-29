"""make_shortcut.py - makes the "Den-Dev Live" shortcut (double-click to start).

Creates "Den-Dev Live.lnk" in the "1 - LAPTOP" folder and on the Desktop.
The shortcut starts the signed python\\pythonw.exe with app\\launch.pyw, so there
is no black window and Windows Smart App Control allows it.
Run again if you move the folder (SETUP does this for you).
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))       # ...\1 - LAPTOP\app
ROOT = os.path.dirname(HERE)                             # ...\1 - LAPTOP


def ps_quote(s):
    return "'" + s.replace("'", "''") + "'"


def make(lnk_dir):
    pythonw = os.path.join(ROOT, "python", "pythonw.exe")
    if not os.path.isfile(pythonw):                      # development copy: use this Python
        pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    exe = os.path.join(ROOT, "Den-Dev Live.exe")          # the signed, renamed pythonw (see sitecustomize.py)
    if os.path.isfile(exe):
        target, args = exe, ""
    else:
        target, args = pythonw, '"' + os.path.join(HERE, "launch.pyw") + '"'
    lnk = os.path.join(lnk_dir, "Den-Dev Live.lnk")
    script = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut(" + ps_quote(lnk) + ");"
        "$s.TargetPath = " + ps_quote(target) + ";"
        "$s.Arguments = " + ps_quote(args) + ";"
        "$s.WorkingDirectory = " + ps_quote(HERE) + ";"
        "$s.IconLocation = " + ps_quote(os.path.join(HERE, "icon.ico") + ",0") + ";"
        "$s.Description = 'Den-Dev Live - phone mirror for streaming';"
        "$s.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                   check=True, creationflags=0x08000000)
    return lnk


def desktop():
    r = subprocess.run(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                       capture_output=True, text=True, creationflags=0x08000000)
    return r.stdout.strip()


def main():
    made = []
    if not os.path.isfile(os.path.join(ROOT, "Den-Dev Live.exe")):
        made.append(make(ROOT))     # with the exe in the folder, the folder needs no shortcut
    d = desktop()
    if d and os.path.isdir(d):
        made.append(make(d))
    for m in made:
        print("  shortcut:", m)


if __name__ == "__main__":
    main()
