"""Tell whether an app such as OneDrive uploads a folder."""
import os
import sys
from pathlib import Path


def sync_service(root):
    """The name of the app that uploads this folder, if one does."""
    home = Path.home()
    places = [(home / "Library/Mobile Documents", "iCloud Drive"), (home / "Dropbox", "Dropbox")]
    places += [(Path(os.environ[k]), "OneDrive") for k in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer")
               if os.environ.get(k)]
    places += [(Path(p), "OneDrive or SharePoint") for p in _windows_mounts()]
    mac = home / "Library/CloudStorage"
    if mac in root.parents:
        return root.relative_to(mac).parts[0].split("-")[0]
    for place, name in places:
        if place == root or place in root.parents:
            return name
    return None


def _windows_mounts():
    """Synced SharePoint libraries on Windows sit in ordinary-looking folders, which only the registry names."""
    if sys.platform != "win32":
        return []
    import winreg
    found = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\SyncEngines\Providers\OneDrive") as key:
            for n in range(winreg.QueryInfoKey(key)[0]):
                with winreg.OpenKey(key, winreg.EnumKey(key, n)) as mount:
                    found.append(winreg.QueryValueEx(mount, "MountPoint")[0])
    except OSError:
        pass
    return found
