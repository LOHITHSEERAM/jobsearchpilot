import subprocess
import sys


def _quote(value):
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


def command(title, message):
    script = f'display notification "{_quote(message)}" with title "{_quote(title)}"'
    return ["osascript", "-e", script]


def send(title, message):
    if sys.platform != "darwin":
        return False
    try:
        subprocess.run(command(title, message), check=False, timeout=10)
        return True
    except Exception:
        return False
