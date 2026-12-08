"""Ask the user to approve one write action (ImpEx import, Groovy script) before it runs.

The question is shown in a native dialog on the user's screen (macOS: osascript, Windows:
PowerShell MessageBox, Linux: zenity/kdialog), with Cancel as the default button. An agent that
runs the CLI cannot answer it. Without a screen, the question is asked on the terminal (stdin
and stderr must both be a TTY) and the user must type the environment name. With neither, the
action is refused. There is no flag or environment variable that skips this.
"""
import os
import shutil
import subprocess
import sys

_MSG_VAR = "SAP_COMMERCE_DIALOG_MESSAGE"
RUN = "Run"
TITLE = "sap-commerce HAC: approve write"
# Fixed scripts: the message reaches them only through the environment variable above, never as
# script source, so no quoting rule of AppleScript or PowerShell matters.
_MAC_SCRIPT = ('button returned of (display dialog (system attribute "%s") with title "%s" '
               'buttons {"Cancel", "%s"} default button "Cancel" cancel button "Cancel" '
               'with icon caution giving up after 600)' % (_MSG_VAR, TITLE, RUN))
_WIN_SCRIPT = ("Add-Type -AssemblyName System.Windows.Forms; "
               "[System.Windows.Forms.MessageBox]::Show($env:%s, '%s', 'OKCancel', 'Warning', 'Button2')"
               % (_MSG_VAR, TITLE))

PREVIEW_LINES = 30
PREVIEW_CHARS = 2500


class ApprovalError(Exception):
    pass


def preview(text):
    """The first lines of the script for the dialog, saying how much is left out."""
    lines = text.splitlines()
    shown = "\n".join(lines[:PREVIEW_LINES])
    cut = len(lines) > PREVIEW_LINES or len(shown) > PREVIEW_CHARS
    shown = shown[:PREVIEW_CHARS]
    if cut:
        shown += ("\n… %d lines in all; only the start is shown here. Approve only if you have read "
                  "the whole script (same sha256) in the chat." % len(lines))
    return shown


def _dialog_command(message, platform=None):
    """argv of a Run/Cancel dialog, or None if no dialog can be shown."""
    platform = platform or sys.platform
    if platform == "darwin":
        return ["osascript", "-e", _MAC_SCRIPT]
    if platform.startswith("win"):
        return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _WIN_SCRIPT]
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return None
    if shutil.which("zenity"):
        return ["zenity", "--question", "--no-markup", "--default-cancel", "--title=" + TITLE,
                "--ok-label=" + RUN, "--cancel-label=Cancel", "--text=" + message]
    if shutil.which("kdialog"):
        return ["kdialog", "--title", TITLE, "--warningcontinuecancel", message]
    return None


def _approved_by_dialog(argv, proc):
    out = (proc.stdout or "").strip()
    if argv[0] == "osascript":
        return proc.returncode == 0 and out == RUN
    if argv[0].startswith("powershell"):
        return proc.returncode == 0 and out == "OK"
    return proc.returncode == 0  # zenity / kdialog: exit 0 = Run / Continue


def _ask_terminal(message, env_name, stdin, stderr):
    stderr.write("\n%s\n\nType the environment name (%s) to run it, anything else cancels: " % (message, env_name))
    stderr.flush()
    return stdin.readline().strip() == env_name


def ask(message, env_name, platform=None, stdin=None, stderr=None):
    """Return normally if the user approved; raise ApprovalError otherwise."""
    stdin, stderr = stdin or sys.stdin, stderr or sys.stderr
    argv = _dialog_command(message, platform)
    if argv:
        env = dict(os.environ)
        env[_MSG_VAR] = message
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, timeout=630, env=env)
        except FileNotFoundError:
            argv = None
        except subprocess.TimeoutExpired:
            raise ApprovalError("No answer in the approval dialog (timed out); nothing was run.")
        else:
            if _approved_by_dialog(argv, proc):
                return
            raise ApprovalError("Not approved in the dialog; nothing was run.")
    if stdin.isatty() and stderr.isatty():
        if _ask_terminal(message, env_name, stdin, stderr):
            return
        raise ApprovalError("Not approved; nothing was run.")
    raise ApprovalError("Cannot ask for approval here (no screen for a dialog and no terminal). "
                        "Run the command yourself in a terminal; nothing was run.")
