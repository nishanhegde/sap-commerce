"""Dynatrace API tokens in the OS password store. A token is never printed or put on a command line.

  macOS    Keychain (`security`; the token goes in on stdin)
  Windows  Credential Manager (advapi32 CredRead/CredWrite via ctypes)
  Linux    Secret Service, i.e. GNOME Keyring / KWallet (`secret-tool`; token on stdin)
  any OS   environment variable SAP_COMMERCE_DYNATRACE_TOKEN_<ENV ID>, checked first

Each token is stored under the exact Dynatrace environment URL it was created for (the
"account"), and the CLI only ever sends it to that URL.
"""
import os
import re
import shutil
import subprocess
import sys
from urllib.parse import urlsplit

SERVICE = "sap-commerce-dynatrace"
_TOKEN_RE = re.compile(r"^[A-Za-z0-9._-]{20,1000}$")
_ACCOUNT_RE = re.compile(r"^https://[A-Za-z0-9.-]+(:\d+)?(/[A-Za-z0-9._~-]+)*$")


class TokenError(Exception):
    pass


def env_var_name(account):
    """SAP_COMMERCE_DYNATRACE_TOKEN_<id>: the environment id (last path segment) or the host's first label."""
    p = urlsplit(account)
    ident = p.path.rstrip("/").rsplit("/", 1)[-1] or (p.hostname or "").split(".")[0]
    return "SAP_COMMERCE_DYNATRACE_TOKEN_" + re.sub(r"[^A-Za-z0-9]", "_", ident).upper()


def check_token(token):
    if not _TOKEN_RE.match(token or ""):
        raise TokenError("That does not look like a Dynatrace API token (expected something like "
                         "dt0c01.ABC….XYZ…: letters, digits, '.', '_' or '-').")


def check_account(account):
    if not _ACCOUNT_RE.match(account or ""):
        raise TokenError("Unusable Dynatrace URL for the token store: %r" % account)


def backend(platform=None):
    platform = platform or sys.platform
    if platform == "darwin":
        return "keychain"
    if platform.startswith("win"):
        return "wincred"
    return "secret-tool" if shutil.which("secret-tool") else None


BACKEND_NAMES = {"keychain": "macOS Keychain", "wincred": "Windows Credential Manager",
                 "secret-tool": "Secret Service (GNOME Keyring / KWallet)"}


def _run(argv, stdin=None):
    try:
        return subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=30)
    except FileNotFoundError:
        raise TokenError("%s not found" % argv[0])
    except subprocess.TimeoutExpired:
        raise TokenError("%s timed out (is the keychain locked and waiting for a password?)" % argv[0])


# ---------- macOS ----------

def _keychain_get(account):
    proc = _run(["security", "find-generic-password", "-s", SERVICE, "-a", account, "-w"])
    if proc.returncode == 44:  # errSecItemNotFound
        return None
    if proc.returncode != 0:
        raise TokenError("Keychain: %s" % proc.stderr.strip())
    return proc.stdout.strip() or None


def _keychain_set(account, token):
    # `security -i` reads the command from stdin, so the token never appears in the process list.
    # account and token are validated above: no quotes, spaces or newlines.
    proc = _run(["security", "-i"], 'add-generic-password -U -s %s -a "%s" -w "%s"\n' % (SERVICE, account, token))
    if proc.returncode != 0 or "error" in (proc.stderr or "").lower():
        raise TokenError("Keychain: could not store the token (%s)" % (proc.stderr or "").strip()[:300])


def _keychain_delete(account):
    proc = _run(["security", "delete-generic-password", "-s", SERVICE, "-a", account])
    return proc.returncode == 0


# ---------- Linux ----------

def _secret_tool_get(account):
    proc = _run(["secret-tool", "lookup", "service", SERVICE, "account", account])
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def _secret_tool_set(account, token):
    proc = _run(["secret-tool", "store", "--label=%s %s" % (SERVICE, account),
                 "service", SERVICE, "account", account], token)
    if proc.returncode != 0:
        raise TokenError("secret-tool: could not store the token (%s)" % proc.stderr.strip()[:300])


def _secret_tool_delete(account):
    return _run(["secret-tool", "clear", "service", SERVICE, "account", account]).returncode == 0


# ---------- Windows ----------

def _wincred():
    import ctypes
    from ctypes import wintypes

    class FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

    class CREDENTIALW(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                    ("Comment", wintypes.LPWSTR), ("LastWritten", FILETIME),
                    ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                    ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
                    ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
                    ("UserName", wintypes.LPWSTR)]

    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    adv.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                              ctypes.POINTER(ctypes.POINTER(CREDENTIALW))]
    adv.CredReadW.restype = wintypes.BOOL
    adv.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIALW), wintypes.DWORD]
    adv.CredWriteW.restype = wintypes.BOOL
    adv.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    adv.CredDeleteW.restype = wintypes.BOOL
    adv.CredFree.argtypes = [ctypes.c_void_p]
    adv.CredFree.restype = None
    return ctypes, CREDENTIALW, adv


_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_ERROR_NOT_FOUND = 1168


def _target(account):
    return "%s:%s" % (SERVICE, account)


def _wincred_get(account):
    ctypes, CREDENTIALW, adv = _wincred()
    pcred = ctypes.POINTER(CREDENTIALW)()
    if not adv.CredReadW(_target(account), _CRED_TYPE_GENERIC, 0, ctypes.byref(pcred)):
        err = ctypes.get_last_error()
        if err == _ERROR_NOT_FOUND:
            return None
        raise TokenError("Credential Manager: CredRead failed (error %d)" % err)
    try:
        c = pcred.contents
        return bytes(bytearray(c.CredentialBlob[:c.CredentialBlobSize])).decode("utf-8") or None
    finally:
        adv.CredFree(pcred)


def _wincred_set(account, token):
    ctypes, CREDENTIALW, adv = _wincred()
    blob = token.encode("utf-8")
    buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
    cred = CREDENTIALW()
    cred.Type = _CRED_TYPE_GENERIC
    cred.TargetName = _target(account)
    cred.Comment = "Dynatrace API token (sap-commerce-dynatrace skill)"
    cred.CredentialBlobSize = len(blob)
    cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
    cred.Persist = _CRED_PERSIST_LOCAL_MACHINE
    cred.UserName = "api-token"
    if not adv.CredWriteW(ctypes.byref(cred), 0):
        raise TokenError("Credential Manager: CredWrite failed (error %d)" % ctypes.get_last_error())


def _wincred_delete(account):
    ctypes, _, adv = _wincred()
    return bool(adv.CredDeleteW(_target(account), _CRED_TYPE_GENERIC, 0))


_GET = {"keychain": _keychain_get, "wincred": _wincred_get, "secret-tool": _secret_tool_get}
_SET = {"keychain": _keychain_set, "wincred": _wincred_set, "secret-tool": _secret_tool_set}
_DELETE = {"keychain": _keychain_delete, "wincred": _wincred_delete, "secret-tool": _secret_tool_delete}


# ---------- asking the user (a native dialog, so the token never passes through the agent) ----------

_MSG_VAR = "SAP_COMMERCE_DIALOG_MESSAGE"
# Fixed scripts: the message reaches them only through the environment variable above, never as
# script source, so no quoting rule of AppleScript or PowerShell matters.
_MAC_SCRIPT = ('text returned of (display dialog (system attribute "%s") default answer "" '
               'with hidden answer with title "sap-commerce" buttons {"Cancel", "Save"} '
               'default button "Save" giving up after 300)' % _MSG_VAR)
_WIN_SCRIPT = ("$c = Get-Credential -UserName 'api-token' -Message $env:%s; if ($c) { "
               "[Runtime.InteropServices.Marshal]::PtrToStringBSTR("
               "[Runtime.InteropServices.Marshal]::SecureStringToBSTR($c.Password)) }" % _MSG_VAR)


def _dialog_command(message, platform=None):
    """argv of a hidden-input dialog that prints only the entered text, or None if none is available.

    The message is passed in the environment (_MSG_VAR) or as a plain argv element (no shell)."""
    platform = platform or sys.platform
    if platform == "darwin":
        return ["osascript", "-e", _MAC_SCRIPT]
    if platform.startswith("win"):
        return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _WIN_SCRIPT]
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return None  # headless (SSH, server, container): no screen to show a dialog on
    if shutil.which("zenity"):
        return ["zenity", "--password", "--title=%s" % message]
    if shutil.which("kdialog"):
        return ["kdialog", "--title", "sap-commerce", "--password", message]
    return None


def ask_token(message, platform=None):
    """Ask the user for a token in a native dialog. Returns the token; raises TokenError if cancelled."""
    argv = _dialog_command(message, platform)
    if not argv:
        raise TokenError("Cannot show a dialog here (no screen, or neither zenity nor kdialog installed). "
                         "Ask the user to run `token set` in their terminal, or to set the environment "
                         "variable shown by `config`.")
    env = dict(os.environ)
    env[_MSG_VAR] = message
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=330, env=env)
    except FileNotFoundError:
        raise TokenError("%s not found. Run `token set` in a terminal instead." % argv[0])
    except subprocess.TimeoutExpired:
        raise TokenError("No answer in the token dialog (timed out).")
    token = (proc.stdout or "").strip()
    if proc.returncode != 0 or not token:
        raise TokenError("Token dialog cancelled; nothing stored.")
    return token


# ---------- public ----------

def get_token(account, environ=None):
    """(token, source) or (None, None). Source names where it came from, never the token."""
    check_account(account)
    environ = os.environ if environ is None else environ
    var = env_var_name(account)
    if environ.get(var):
        return environ[var].strip(), "environment variable %s" % var
    b = backend()
    if b:
        tok = _GET[b](account)
        if tok:
            return tok, BACKEND_NAMES[b]
    return None, None


def set_token(account, token):
    check_account(account)
    check_token(token)
    b = backend()
    if not b:
        raise TokenError("No password store found (install `secret-tool`, package libsecret-tools), "
                         "or set the environment variable %s instead." % env_var_name(account))
    _SET[b](account, token)
    return BACKEND_NAMES[b]


def delete_token(account):
    check_account(account)
    b = backend()
    return bool(b and _DELETE[b](account))
