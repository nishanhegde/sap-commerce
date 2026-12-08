"""Ask the user to approve one write action (ImpEx import, Groovy script) before it runs.

The question is shown in a native dialog on the user's screen (macOS: osascript, Windows:
PowerShell MessageBox, Linux: zenity/kdialog), with Cancel as the default button. An agent that
runs the CLI cannot answer it through the CLI. (An agent with unrestricted shell access could
still drive the browser by other means: this gate keeps the skill's own path honest; the agent's
tool permissions are the other half.) Without a screen, the question is asked on the terminal (stdin
and stderr must both be a TTY) and the user must type the environment name. With neither, the
action is refused. There is no flag or environment variable that skips this.
"""
import html
import os
import subprocess
import sys
import unicodedata

_MSG_VAR = "SAP_COMMERCE_DIALOG_MESSAGE"
RUN = "Run"
TITLE = "sap-commerce HAC: approve write"
# Fixed scripts: the message reaches them only through the environment variable above, never as
# script source, so no quoting rule of AppleScript or PowerShell matters.
_MAC_SCRIPT = ('button returned of (display dialog (system attribute "%s") with title "%s" '
               'buttons {"Cancel", "%s"} default button "Cancel" cancel button "Cancel" '
               'with icon caution giving up after 600)' % (_MSG_VAR, TITLE, RUN))
# The owner window is TopMost, so the box opens above all windows instead of behind the
# active one (Windows' focus-stealing prevention); Cancel (Button2) stays the default.
_WIN_SCRIPT = ("Add-Type -AssemblyName System.Windows.Forms; "
               "$owner = New-Object System.Windows.Forms.Form -Property @{ TopMost = $true }; "
               "[System.Windows.Forms.MessageBox]::Show($owner, $env:%s, '%s', 'OKCancel', 'Warning', 'Button2')"
               % (_MSG_VAR, TITLE))

HEAD_LINES, TAIL_LINES, LINE_CHARS = 20, 10, 160
# Dialog programs by absolute path (never looked up on PATH), started with only these variables.
_MAC_OSASCRIPT = "/usr/bin/osascript"
_LINUX_DIRS = ("/usr/bin", "/bin")
_ENV_KEEP = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
             "HOME", "LANG", "LC_ALL", "SystemRoot", "SYSTEMROOT", "windir", "USERPROFILE", "TEMP", "TMP")


class ApprovalError(Exception):
    pass


def clean(text):
    """Control and invisible format characters (bidi overrides, zero-width …) made visible."""
    return "".join(c if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Zl", "Zp")
                   else "\\u%04x" % ord(c) for c in text)


def _line(line):
    line = clean(line)
    return line if len(line) <= LINE_CHARS else line[:LINE_CHARS] + " …(+%d chars)" % (len(line) - LINE_CHARS)


def preview(text):
    """Start and end of the script for the dialog (long lines cut), saying what is left out."""
    lines = text.splitlines()
    if len(lines) <= HEAD_LINES + TAIL_LINES:
        shown = [_line(x) for x in lines]
    else:
        shown = ([_line(x) for x in lines[:HEAD_LINES]]
                 + ["… %d lines not shown …" % (len(lines) - HEAD_LINES - TAIL_LINES)]
                 + [_line(x) for x in lines[-TAIL_LINES:]])
    out = "\n".join(shown)
    if len(shown) != len(lines) or any(len(x) > LINE_CHARS for x in lines):
        out += ("\n\n(%d lines in all, not all shown. Approve only if you have read the whole script, "
                "with the same sha256, in the chat.)" % len(lines))
    return out


def _find(name):
    for d in _LINUX_DIRS:
        path = os.path.join(d, name)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def _dialog_command(message, platform=None):
    """argv of a Run/Cancel dialog, or None if no dialog can be shown."""
    platform = platform or sys.platform
    if platform == "darwin":
        return [_MAC_OSASCRIPT, "-e", _MAC_SCRIPT]
    if platform.startswith("win"):
        root = os.environ.get("SystemRoot") or r"C:\Windows"
        return [os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe"),
                "-NoProfile", "-NonInteractive", "-Command", _WIN_SCRIPT]
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return None
    zenity, kdialog = _find("zenity"), _find("kdialog")
    if zenity:
        return [zenity, "--question", "--no-markup", "--default-cancel", "--title=" + TITLE,
                "--ok-label=" + RUN, "--cancel-label=Cancel", "--text=" + message]
    if kdialog:  # kdialog renders rich text: pass the message escaped, as rich text
        return [kdialog, "--title", TITLE, "--warningcontinuecancel",
                "<qt>" + html.escape(message).replace("\n", "<br>") + "</qt>"]
    return None


def _approved_by_dialog(argv, proc):
    out = (proc.stdout or "").strip()
    prog = os.path.basename(argv[0]).lower()
    if prog == "osascript":
        return proc.returncode == 0 and out == RUN
    if prog.startswith("powershell"):
        return proc.returncode == 0 and out == "OK"
    return proc.returncode == 0  # zenity / kdialog: exit 0 = Run / Continue


def _ask_terminal(message, env_name, stdin, stderr):
    stderr.write("\n%s\n\nType the environment name (%s) to run it, anything else cancels: " % (message, env_name))
    stderr.flush()
    return stdin.readline().strip() == env_name


def ask(message, env_name, platform=None, stdin=None, stderr=None):
    """Return normally if the user approved; raise ApprovalError otherwise."""
    stdin, stderr = stdin or sys.stdin, stderr or sys.stderr
    message = clean(message)
    argv = _dialog_command(message, platform)
    if argv:
        env = {k: os.environ[k] for k in _ENV_KEEP if k in os.environ}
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
