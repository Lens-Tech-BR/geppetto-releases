"""
Notificações nativas do sistema operacional (macOS, Windows, Linux).

- macOS: osascript (display notification); em "precisa de você", pula o ícone do Dock via pyobjc.
- Windows: toast via WinRT por PowerShell (XML de toast), oculto por `proc.run_hidden`; pisca o
  botão na barra de tarefas (FlashWindowEx) em avisos urgentes.
- Linux: notify-send (com -u critical em avisos urgentes).
"""

import asyncio
import logging
import shutil
import subprocess
import sys
import xml.sax.saxutils

from .proc import run_hidden

logger = logging.getLogger("geppetto.notify")


def _escape_applescript(text: str) -> str:
    """Escapa aspas e barras invertidas para uso dentro de string AppleScript."""
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _macos_notify(title: str, message: str, urgent: bool) -> bool:
    """osascript direto: UNUserNotificationCenter sem autorização e NSUserNotificationCenter (obsoleto)
    descartam as notificações em silêncio no Geppetto.app, sem levantar exceção."""
    try:
        esc_title = _escape_applescript(title)
        esc_msg = _escape_applescript(message)
        cmd = ["osascript", "-e", f'display notification "{esc_msg}" with title "{esc_title}"']
        run_hidden(cmd, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _macos_bounce_dock(urgent)
        return True
    except Exception:
        logger.exception("falha ao disparar osascript no macOS")
        return False


def _macos_bounce_dock(urgent: bool) -> None:
    if not urgent:
        return
    try:
        from AppKit import NSApplication, NSCriticalRequest

        app = NSApplication.sharedApplication()
        if app:
            app.requestUserAttention_(NSCriticalRequest)
    except Exception:
        pass


PS_TOAST_TEMPLATE = """
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$template = @"
<toast>
    <visual>
        <binding template="ToastGeneric">
            <text>{xml_title}</text>
            <text>{xml_msg}</text>
        </binding>
    </visual>
</toast>
"@
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml($template)
$toast = New-Object Windows.UI.Notifications.ToastNotification $xml
try {
    [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("Geppetto").Show($toast)
} catch {
    $fallback = "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe"
    [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($fallback).Show($toast)
}
"""


def _windows_notify(title: str, message: str, urgent: bool) -> bool:
    xml_title = xml.sax.saxutils.escape(title)
    xml_msg = xml.sax.saxutils.escape(message)
    ps_script = PS_TOAST_TEMPLATE.replace("{xml_title}", xml_title).replace("{xml_msg}", xml_msg)
    cmd = ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script]
    try:
        run_hidden(cmd, check=False, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        logger.exception("falha ao disparar toast no Windows")
        return False

    if urgent:
        _windows_flash()
    return True


def _windows_flash() -> None:
    try:
        import ctypes
        from ctypes import wintypes

        class FLASHWINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.UINT),
                ("hwnd", wintypes.HWND),
                ("dwFlags", wintypes.DWORD),
                ("uCount", wintypes.UINT),
                ("dwTimeout", wintypes.DWORD),
            ]

        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if hwnd:
            finfo = FLASHWINFO()
            finfo.cbSize = ctypes.sizeof(FLASHWINFO)
            finfo.hwnd = hwnd
            finfo.dwFlags = 0x00000003 | 0x0000000C  # FLASHW_ALL | FLASHW_TIMERNOFG
            finfo.uCount = 3
            finfo.dwTimeout = 0
            user32.FlashWindowEx(ctypes.byref(finfo))
    except Exception:
        pass


def _linux_notify(title: str, message: str, urgent: bool) -> bool:
    if shutil.which("notify-send"):
        cmd = ["notify-send"]
        if urgent:
            cmd.extend(["-u", "critical"])
        cmd.extend([title, message])
        try:
            run_hidden(cmd, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except Exception:
            logger.exception("falha ao disparar notify-send no Linux")
            return False
    return False


def _send_sync(title: str, message: str, urgent: bool) -> None:
    try:
        if sys.platform == "darwin":
            _macos_notify(title, message, urgent)
        elif sys.platform == "win32":
            _windows_notify(title, message, urgent)
        elif sys.platform.startswith("linux"):
            _linux_notify(title, message, urgent)
    except Exception:
        logger.exception("falha na notificação")


def show(title: str, message: str, *, urgent: bool = False) -> None:
    """Dispara a notificação adequada para a plataforma atual sem bloquear o loop asyncio."""
    try:
        loop = asyncio.get_running_loop()
        loop.run_in_executor(None, _send_sync, title, message, urgent)
    except RuntimeError:
        _send_sync(title, message, urgent)
