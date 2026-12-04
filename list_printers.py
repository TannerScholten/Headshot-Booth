"""Diagnostic CLI to enumerate Windows printers and inspect Canon SELPHY CP1500 GDI metrics.

Usage:
    python list_printers.py
    python list_printers.py --printer "Canon SELPHY CP1500"
    python list_printers.py --json
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List, Optional

from src.config import config
from src.print_worker import (
    HAS_WIN32,
    IS_WINDOWS,
    check_borderless_dc_metrics,
    decode_spooler_fault,
    get_cloned_session_devmode,
)

if HAS_WIN32:
    import pywintypes
    import win32con
    import win32gui
    import win32print
    import win32ui

    _WIN32_EXC = (ValueError, NotImplementedError, OSError, pywintypes.error)
else:
    _WIN32_EXC = (ValueError, NotImplementedError, OSError)


def inspect_printer_dc(printer_name: str, hprinter: Any) -> Dict[str, Any]:
    """Query read-only GetDeviceCaps geometry and borderless status for printer_name."""
    dc = None
    try:
        devmode = get_cloned_session_devmode(hprinter, printer_name, is_landscape=True)
        if devmode is not None:
            hdc_handle = win32gui.CreateDC("WINSPOOL", printer_name, devmode)
            try:
                dc = win32ui.CreateDCFromHandle(hdc_handle)
            except Exception:
                win32gui.DeleteDC(hdc_handle)
                raise
        else:
            dc = win32ui.CreateDC()
            dc.CreatePrinterDC(printer_name)

        horz_res = int(dc.GetDeviceCaps(win32con.HORZRES))
        vert_res = int(dc.GetDeviceCaps(win32con.VERTRES))
        phys_w = int(dc.GetDeviceCaps(win32con.PHYSICALWIDTH))
        phys_h = int(dc.GetDeviceCaps(win32con.PHYSICALHEIGHT))
        off_x = int(dc.GetDeviceCaps(win32con.PHYSICALOFFSETX))
        off_y = int(dc.GetDeviceCaps(win32con.PHYSICALOFFSETY))
        dpi_x = int(dc.GetDeviceCaps(win32con.LOGPIXELSX))
        dpi_y = int(dc.GetDeviceCaps(win32con.LOGPIXELSY))

        warning = check_borderless_dc_metrics(
            horz_res, vert_res, phys_w, phys_h, off_x, off_y, dpi_x, dpi_y
        )
        return {
            "dc_accessible": True,
            "horz_res": horz_res,
            "vert_res": vert_res,
            "physical_width": phys_w,
            "physical_height": phys_h,
            "physical_offset_x": off_x,
            "physical_offset_y": off_y,
            "dpi_x": dpi_x,
            "dpi_y": dpi_y,
            "dc_orientation": "landscape" if horz_res >= vert_res else "portrait",
            "borderless_ok": warning is None,
            "borderless_warning": warning,
        }
    except Exception as exc:
        return {
            "dc_accessible": False,
            "error": str(exc),
            "borderless_ok": False,
            "borderless_warning": None,
        }
    finally:
        if dc is not None:
            try:
                dc.DeleteDC()
            except Exception:
                pass


def discover_printers(target_name: Optional[str] = None, inspect_all_dcs: bool = False) -> Dict[str, Any]:
    """Enumerate installed printers and inspect target/SELPHY printer capabilities."""
    configured_target = target_name or str(getattr(config, "printer_name", "Canon SELPHY CP1500"))

    if not HAS_WIN32:
        return {
            "platform": sys.platform,
            "win32_available": False,
            "configured_printer": configured_target,
            "default_printer": None,
            "printers": [],
            "note": (
                "pywin32 is not available in this environment. "
                "On Windows 11, install requirements.txt to inspect live WinSpool queues."
            ),
        }

    try:
        default_printer = win32print.GetDefaultPrinter()
    except _WIN32_EXC:
        default_printer = None

    flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
    raw_entries = win32print.EnumPrinters(flags)
    results: List[Dict[str, Any]] = []

    for entry in raw_entries:
        name = entry[2]
        is_target = (name.lower() == configured_target.lower()) or ("selphy" in name.lower())
        item: Dict[str, Any] = {
            "name": name,
            "is_default": name == default_printer,
            "matches_configured": name.lower() == configured_target.lower(),
            "is_selphy": "selphy" in name.lower(),
        }

        hprinter = None
        try:
            hprinter = win32print.OpenPrinter(name)
            info2 = win32print.GetPrinter(hprinter, 2)
            p_status = int(info2.get("Status", 0))
            p_attrs = int(info2.get("Attributes", 0))
            fault = decode_spooler_fault(0, p_status, p_attrs)

            item.update(
                {
                    "driver_name": info2.get("pDriverName", ""),
                    "port_name": info2.get("pPortName", ""),
                    "queued_jobs": int(info2.get("cJobs", 0)),
                    "status_code": p_status,
                    "attributes": p_attrs,
                    "online": fault is None,
                    "status_summary": fault or "Ready / Online",
                }
            )

            devmode = get_cloned_session_devmode(hprinter, name, is_landscape=True)
            if devmode is not None:
                item["devmode"] = {
                    "form_name": getattr(devmode, "FormName", ""),
                    "paper_size": int(getattr(devmode, "PaperSize", 0)),
                    "paper_width_01mm": int(getattr(devmode, "PaperWidth", 0)),
                    "paper_length_01mm": int(getattr(devmode, "PaperLength", 0)),
                    "orientation": int(getattr(devmode, "Orientation", 0)),
                    "driver_extra_bytes": int(getattr(devmode, "DriverExtra", 0)),
                }

            if is_target or inspect_all_dcs:
                item["device_caps"] = inspect_printer_dc(name, hprinter)
        except _WIN32_EXC as exc:
            item["error"] = str(exc)
        finally:
            if hprinter is not None:
                try:
                    win32print.ClosePrinter(hprinter)
                except _WIN32_EXC:
                    pass

        results.append(item)

    return {
        "platform": sys.platform,
        "win32_available": IS_WINDOWS and HAS_WIN32,
        "configured_printer": configured_target,
        "default_printer": default_printer,
        "printers": results,
    }


def _ascii_safe(value: Any) -> str:
    """Ensure human-readable CLI output stays 7-bit ASCII safe across cp437/cp1252/UTF-8 pipes."""
    return str(value).encode("ascii", errors="replace").decode("ascii")


def _print_human_report(report: Dict[str, Any]) -> None:
    print("=" * 72)
    print("Party Print Booth - Windows Printer & SELPHY CP1500 Preflight Check")
    print("=" * 72)
    print(f"Configured Printer : {_ascii_safe(report['configured_printer'])}")
    print(f"Windows Default    : {_ascii_safe(report.get('default_printer') or '(none)')}")

    if not report["win32_available"]:
        print(f"\n[INFO] {_ascii_safe(report.get('note'))}")
        return

    printers = report["printers"]
    if not printers:
        print("\n[WARNING] No Windows printers found.")
        return

    print(f"Discovered Queues  : {len(printers)}\n")
    found_configured = False

    for idx, p in enumerate(printers, start=1):
        tags = []
        if p.get("matches_configured"):
            tags.append("CONFIGURED TARGET")
            found_configured = True
        elif p.get("is_selphy"):
            tags.append("SELPHY CANDIDATE")
        if p.get("is_default"):
            tags.append("DEFAULT")
        tag_str = f" [{' | '.join(tags)}]" if tags else ""

        print(f"{idx}. {_ascii_safe(p['name'])}{tag_str}")
        if "error" in p:
            print(f"   Status   : ERROR opening queue ({_ascii_safe(p['error'])})")
            continue

        print(f"   Driver   : {_ascii_safe(p.get('driver_name'))}  (Port: {_ascii_safe(p.get('port_name'))})")
        print(f"   Status   : {_ascii_safe(p.get('status_summary'))}  (Spooler jobs: {p.get('queued_jobs')})")

        dm = p.get("devmode")
        if dm:
            print(
                f"   DEVMODE  : form='{_ascii_safe(dm['form_name'])}', paperSize={dm['paper_size']}, "
                f"size={dm['paper_width_01mm']/10:.1f}x{dm['paper_length_01mm']/10:.1f}mm, "
                f"extra={dm['driver_extra_bytes']}B"
            )

        caps = p.get("device_caps")
        if caps:
            if not caps.get("dc_accessible"):
                print(f"   GDI Caps : Could not open Printer DC ({_ascii_safe(caps.get('error'))})")
            else:
                verdict = (
                    "BORDERLESS OK"
                    if caps.get("borderless_ok")
                    else "WARNING: BORDERED MARGINS DETECTED"
                )
                print(
                    f"   GDI Caps : {caps['horz_res']}x{caps['vert_res']} px @ "
                    f"{caps['dpi_x']}x{caps['dpi_y']} DPI "
                    f"(phys={caps['physical_width']}x{caps['physical_height']}, "
                    f"offset={caps['physical_offset_x']},{caps['physical_offset_y']}) -> [{verdict}]"
                )
                if caps.get("borderless_warning"):
                    print(f"   ACTION   : {_ascii_safe(caps['borderless_warning'])}")
        print()

    if not found_configured:
        print(
            f"[NOTE] Configured printer '{_ascii_safe(report['configured_printer'])}' is not currently installed.\n"
            f"       Copy an exact printer name above into config.json -> printer.printer_name,\n"
            f"       or set printer.dry_run = true for offline simulation."
        )


def main(argv: Optional[List[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(
        description="List installed Windows printers and inspect Canon SELPHY CP1500 borderless GDI settings."
    )
    parser.add_argument(
        "--printer",
        default=None,
        help="Specific printer queue name to inspect (defaults to config.json printer.printer_name).",
    )
    parser.add_argument(
        "--all-dcs",
        action="store_true",
        help="Query GDI GetDeviceCaps on every installed printer queue (not just target/SELPHY).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON output.",
    )
    args = parser.parse_args(argv)

    report = discover_printers(target_name=args.printer, inspect_all_dcs=args.all_dcs)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=True))
    else:
        _print_human_report(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
