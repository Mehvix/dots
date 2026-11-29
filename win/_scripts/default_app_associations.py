"""Apply current-user Windows associations using a matching UserChoiceLatest hash tool."""
import ctypes
from ctypes import wintypes
import hashlib
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.request import urlopen
import winreg
import xml.etree.ElementTree as ET


# Upstream cssxn/UserChoiceLatestHash executable tested with this script.
TOOL_SHA256 = "50d652fb08fdc8883b8a30c092a2a100b408e89b764742292720aefbb582d08a"
TOOL_URL = (
    "https://raw.githubusercontent.com/cssxn/UserChoiceLatestHash/"
    "e886603a7694102b71030356cd4be18bf201cc59/UserChoiceLatestHash.exe"
)
TOOL_MISSING = 3  # Tell the PowerShell entry point to ask for consent.
FILE_EXTS = r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts"
URL_ASSOC = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations"
HKCU = winreg.HKEY_CURRENT_USER

query = ctypes.WinDLL("shlwapi").AssocQueryStringW
query.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR,
                  wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
notify = ctypes.WinDLL("shell32").SHChangeNotify
notify.argtypes = [wintypes.LONG, wintypes.UINT, wintypes.LPCVOID, wintypes.LPCVOID]
notify.restype = None


def effective_progid(ext):
    buf = ctypes.create_unicode_buffer(1024)
    size = wintypes.DWORD(len(buf))
    return buf.value if query(0, 20, ext, None, buf, ctypes.byref(size)) == 0 else None


def run_tool(exe, *args):
    result = subprocess.run([exe, *args], capture_output=True, text=True, timeout=10)
    if result.returncode:
        raise RuntimeError(f"hash tool exited {result.returncode}")
    return dict(line.split(": ", 1) for line in result.stdout.splitlines() if ": " in line)


def set_value(path, name, value):
    with winreg.CreateKeyEx(HKCU, path, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


def get_value(path, name):
    try:
        with winreg.OpenKey(HKCU, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except FileNotFoundError:
        return None


def refresh_associations():
    notify(0x08000000, 0, None, None)  # SHCNE_ASSOCCHANGED


def update(exe, template, ext, progid):
    prefix = FILE_EXTS if ext.startswith('.') else URL_ASSOC
    parent = prefix + "\\" + ext + r"\UserChoiceLatest"
    child = parent + r"\ProgId"
    old_progid = get_value(child, "ProgId")
    old_hash = get_value(parent, "Hash")
    if old_progid is not None or old_hash is not None:
        # Don't overwrite a pre-existing entry unless we can also restore it.
        if old_progid is None or old_hash is None:
            raise RuntimeError("existing entry has an unexpected layout")
        verify(exe, ext)

    def write_choice(value):
        set_value(child, "ProgId", value)
        with winreg.OpenKey(HKCU, child) as key:
            ticks = winreg.QueryInfoKey(key)[2]
        timestamp = f"{ticks - ticks % 10_000:016x}"
        canonical = template(assoc=ext, timestamp=timestamp, progid=value)
        set_value(parent, "Hash", run_tool(exe, "-debug", canonical)['hash'])

    try:
        write_choice(progid)
        verify(exe, ext)
        refresh_associations()
        if (effective_progid(ext) or "").lower() != progid.lower():
            raise RuntimeError("Windows did not accept the new association")
    except Exception:
        try:
            if old_progid is not None:
                write_choice(old_progid)
            else:
                for path in (child, parent):
                    try:
                        winreg.DeleteKey(HKCU, path)
                    except FileNotFoundError:
                        pass
            refresh_associations()
        except Exception as rollback_error:
            print(f"{ext}: rollback failed: {rollback_error}", file=sys.stderr)
        raise


def verify(exe, identifier):
    info = run_tool(exe, "-verify", identifier)
    if info.get('choice') != 'UserChoiceLatest' or info.get('match') != 'true':
        raise RuntimeError(f"could not verify the UserChoiceLatest hash for {identifier}")
    return info


def make_template(exe, identifiers):
    # Reuse the device-specific parts of any existing, matching choice.
    orders = {
        '0': 'salt assoc timestamp machine_id progid sid',
        '1': 'salt timestamp assoc sid machine_id progid',
        '2': 'sid timestamp salt assoc machine_id progid',
    }
    for identifier in dict.fromkeys(('.jpg', '.png', '.txt', '.mkv', *identifiers)):
        try:
            info = verify(exe, identifier)
        except RuntimeError:
            continue
        order = orders.get(info.get('mod_class'), '').split()
        if not order:
            continue
        before, _, after = ' '.join(order).partition('salt')
        prefix = ''.join(info[field] for field in before.split())
        suffix = ''.join(info[field] for field in after.split())
        canonical = info['canonical']
        if not (canonical.startswith(prefix) and canonical.endswith(suffix)):
            continue
        info['salt'] = canonical[len(prefix):len(canonical) - len(suffix)]
        return lambda **fields: ''.join(fields.get(field, info[field]) for field in order)
    raise RuntimeError('could not reproduce an existing UserChoiceLatest hash; no defaults changed')


def load_associations(path):
    root = ET.parse(path).getroot()
    if root.tag != 'DefaultAssociations' or not len(root):
        raise ValueError('expected a nonempty DefaultAssociations XML')
    desired = {}
    for row in root:
        identifier, progid = row.get('Identifier', ''), row.get('ProgId', '')
        if (row.tag != 'Association' or not re.fullmatch(r'\.?[\w.+-]+', identifier)
                or identifier == '.' or not re.fullmatch(r'(?:Applications\\)?[\w.+{}-]+', progid, re.I)):
            raise ValueError(f'invalid association: {identifier!r} -> {progid!r}')
        if identifier.lower() in desired:
            raise ValueError(f'duplicate association: {identifier}')
        desired[identifier.lower()] = progid
    return desired


def download_tool(destination):
    with urlopen(TOOL_URL, timeout=30) as response:
        data = response.read(1024 * 1024)
    if hashlib.sha256(data).hexdigest() != TOOL_SHA256:
        raise RuntimeError('downloaded hash tool failed its checksum; nothing was saved')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        temporary = Path(directory) / 'UserChoiceLatestHash.exe'
        temporary.write_bytes(data)
        # On Windows rename fails if the destination already exists.
        temporary.rename(destination)
    print(f'Downloaded and verified {destination}', flush=True)


def main():
    desired = load_associations(sys.argv[1])
    pending = {key: value for key, value in desired.items()
               if (effective_progid(key) or '').casefold() != value.casefold()}
    already = len(desired) - len(pending)
    if not pending:
        print(f'0 changed, {already} already correct, 0 failed.')
        return 0

    exe = Path(sys.argv[2]).absolute()
    if not exe.is_file():
        if exe.exists() or exe.is_symlink():
            raise RuntimeError(f'hash tool path is not an executable file: {exe}')
        if sys.argv[3:] != ['--download-hash-tool']:
            return TOOL_MISSING
        download_tool(exe)
    if hashlib.sha256(exe.read_bytes()).hexdigest() != TOOL_SHA256:
        raise RuntimeError('hash tool does not match the executable tested with this script')
    template = make_template(exe, desired)

    changed, failed = 0, 0
    for identifier, progid in pending.items():
        try:
            try:
                with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, progid):
                    pass
            except FileNotFoundError as error:
                raise RuntimeError(f'handler {progid} is not registered') from error
            update(exe, template, identifier, progid)
            changed += 1
        except Exception as error:
            failed += 1
            print(f'{identifier}: {error}', file=sys.stderr)
    print(f'{changed} changed, {already} already correct, {failed} failed.')
    return bool(failed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        sys.exit(str(error))
