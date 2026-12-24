"""Open the Windows control panel without a console window."""

import ctypes
import os
import subprocess
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parent
    panel = root / "scripts" / "service_panel.ps1"
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    if not all(panel.with_name(name).is_file() for name in ("service_panel.ps1", "services.ps1", "service_monitor.ps1")):
        message = "找不到控制台檔案。請完整解壓縮專案，並將啟動器留在原資料夾。"
    else:
        try:
            result = subprocess.run(
                [powershell, "-NoLogo", "-NoProfile", "-NonInteractive", "-STA", "-File", panel],
                cwd=root,
                creationflags=subprocess.CREATE_NO_WINDOW,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            message = f"無法啟動 Windows PowerShell。系統錯誤碼 {exc.winerror}。"
        else:
            if result.returncode == 0:
                return 0
            message = f"控制台未正常結束。錯誤碼 {result.returncode}。"
    ctypes.windll.user32.MessageBoxW(
        None, message + "\n\n可開啟 scripts 資料夾，雙擊「控制台除錯.bat」查看詳細錯誤。", "機器人控制台", 0x10
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
