"""
pc_cleaner.py
-------------------
Main GUI application. Four tabs:
  0. Quick Clean         - one-button shortcut that cleans only the
                           "safe"-badge categories, for everyday use
  1. Junk Cleanup      - temp/cache/update-leftover files + Recycle Bin
  2. Browser & Network  - browsing history (never cookies) + DNS flush
  3. Startup Manager    - enable/disable auto-start programs (reversibly)

Run with a GUI:      python pc_cleaner.py
Run headless (used by a Task-Scheduler entry, if one exists): python pc_cleaner.py --auto-clean
"""

import startup_timing   # keep first: it starts the start-up stopwatch
import os
import subprocess
import sys
import threading
import time
import queue
import traceback
import tkinter as tk
from tkinter import ttk, messagebox
from datetime import datetime

import junk_cleaner
import browser_cleaner
import diagnostic_report
import disk_space
import startup_manager
import cleanup_history
import error_log
import translations
import settings

startup_timing.mark("modules loaded")


__version__ = "1.7.6"


# ----------------------------------------------------------------------
# Visual theme — one place to tweak colors/fonts for the whole app.
# ----------------------------------------------------------------------
class Theme:
    # Neutral surfaces — a touch cooler and softer than plain gray/white,
    # closer to the slate palette used in most modern app UIs.
    BG = "#eef1f8"
    SURFACE = "#ffffff"
    SURFACE_ALT = "#f6f7fb"
    BORDER = "#e2e5ee"
    SHADOW = "#d7dbe8"
    TEXT = "#1a1d29"
    TEXT_MUTED = "#6b7086"

    # Indigo/violet accent instead of plain blue — reads as more current.
    PRIMARY = "#5b5bf0"
    PRIMARY_DARK = "#4646d1"
    PRIMARY_SOFT = "#eeeefe"
    PRIMARY_TEXT = "#ffffff"

    SUCCESS = "#15915a"
    SUCCESS_SOFT = "#e5f7ee"
    WARNING = "#b35c00"
    WARNING_BG = "#fff4e5"
    DANGER = "#e0464f"
    DANGER_SOFT = "#fdeced"

    FONT_FAMILY = "Segoe UI"
    FONT_BASE = (FONT_FAMILY, 10)
    FONT_MUTED = (FONT_FAMILY, 9)
    FONT_SECTION = (FONT_FAMILY, 12, "bold")
    FONT_TOTAL = (FONT_FAMILY, 11, "bold")
    FONT_TAB = (FONT_FAMILY, 10)
    FONT_MONO = ("Consolas", 9)


def apply_theme(root):
    """Configure ttk styles once, at startup. Widgets below just reference
    these style names (or pick up the defaults automatically)."""
    root.configure(bg=Theme.BG)

    style = ttk.Style(root)
    # "vista" is Windows' native ttk theme, but it renders buttons with the
    # OS's own drawing code and ignores our custom background color (only
    # the text color partially applies). That's what made "Accent.TButton"
    # buttons like "Clean Now" show up as near-invisible white-on-white/gray
    # text. "clam" is drawn entirely by Tk itself, so it honors the
    # background/foreground colors set below and keeps buttons legible.
    for candidate in ("clam", "vista"):
        try:
            style.theme_use(candidate)
            break
        except tk.TclError:
            continue
    else:
        # Neither clam nor vista is available on this Tk build (unusual, but
        # possible on some Windows/Python combos). Fall back to whatever
        # theme actually exists rather than leaving the raw unstyled
        # default active, which is what produced the "classic Windows"
        # look this fix addresses.
        available = style.theme_names()
        if available:
            style.theme_use(available[0])

    style.configure(".", font=Theme.FONT_BASE, background=Theme.BG, foreground=Theme.TEXT)
    style.configure("TFrame", background=Theme.BG)
    style.configure("TLabel", background=Theme.BG, foreground=Theme.TEXT, font=Theme.FONT_BASE)
    style.configure("Muted.TLabel", background=Theme.BG, foreground=Theme.TEXT_MUTED, font=Theme.FONT_MUTED)
    style.configure("Section.TLabel", background=Theme.BG, foreground=Theme.TEXT, font=Theme.FONT_SECTION)
    style.configure("Total.TLabel", background=Theme.BG, foreground=Theme.PRIMARY_DARK, font=Theme.FONT_TOTAL)
    style.configure("Warning.TLabel", background=Theme.WARNING_BG, foreground=Theme.WARNING, font=Theme.FONT_BASE)
    style.configure("Warning.TFrame", background=Theme.WARNING_BG)

    style.configure("TCheckbutton", background=Theme.BG, font=Theme.FONT_BASE)
    style.map("TCheckbutton", background=[("active", Theme.BG)])

    style.configure("TSeparator", background=Theme.BORDER)
    style.configure("Horizontal.TProgressbar", background=Theme.PRIMARY, troughcolor=Theme.PRIMARY_SOFT)

    # Tabs styled as a flat segmented control: unselected tabs sit flush
    # with the page background so only the active one reads as "raised"
    # (via the surface-white fill + bold accent-colored label).
    style.configure("TNotebook", background=Theme.BG, borderwidth=0, tabmargins=(0, 6, 0, 0))
    style.configure(
        "TNotebook.Tab",
        font=Theme.FONT_TAB,
        padding=(18, 10),
        background=Theme.BG,
        foreground=Theme.TEXT_MUTED,
        borderwidth=0,
        focuscolor=Theme.BG,
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", Theme.SURFACE)],
        foreground=[("selected", Theme.PRIMARY_DARK), ("!selected", Theme.TEXT_MUTED)],
        font=[("selected", (Theme.FONT_FAMILY, 10, "bold"))],
        expand=[("selected", (0, 0, 0, 0))],
    )

    style.configure("TButton", font=Theme.FONT_BASE, padding=(13, 7), borderwidth=0, focuscolor=Theme.BG)
    style.map(
        "TButton",
        background=[("active", Theme.SURFACE_ALT), ("!disabled", Theme.SURFACE)],
        foreground=[("!disabled", Theme.TEXT)],
        bordercolor=[("!disabled", Theme.BORDER)],
        relief=[("!disabled", "flat")],
    )
    style.configure(
        "Accent.TButton",
        font=(Theme.FONT_FAMILY, 10, "bold"),
        padding=(16, 9),
        foreground=Theme.PRIMARY_TEXT,
        background=Theme.PRIMARY,
        borderwidth=0,
        focuscolor=Theme.PRIMARY,
    )
    style.map(
        "Accent.TButton",
        background=[("active", Theme.PRIMARY_DARK), ("disabled", Theme.BORDER)],
        foreground=[("disabled", Theme.TEXT_MUTED)],
    )
    style.configure(
        "Danger.TButton",
        font=Theme.FONT_BASE,
        padding=(13, 7),
        foreground=Theme.DANGER,
        borderwidth=0,
        focuscolor=Theme.BG,
    )
    style.map("Danger.TButton", background=[("active", Theme.DANGER_SOFT), ("!disabled", Theme.SURFACE)])

    style.configure(
        "Treeview",
        background=Theme.SURFACE,
        fieldbackground=Theme.SURFACE,
        foreground=Theme.TEXT,
        rowheight=28,
        font=Theme.FONT_BASE,
        borderwidth=0,
    )
    style.configure(
        "Treeview.Heading",
        font=(Theme.FONT_FAMILY, 9, "bold"),
        background=Theme.SURFACE_ALT,
        foreground=Theme.TEXT_MUTED,
        relief="flat",
        padding=(8, 8),
    )
    style.map(
        "Treeview.Heading",
        background=[("active", Theme.SURFACE_ALT)],
    )
    style.map("Treeview", background=[("selected", Theme.PRIMARY)], foreground=[("selected", Theme.PRIMARY_TEXT)])

    style.configure("Card.TFrame", background=Theme.SURFACE)

    return style


def build_full_categories():
    """Junk categories plus the Recycle Bin, which isn't a plain folder
    (it needs the Shell API), so it's added as a special-cased entry.
    """
    cats = junk_cleaner.build_categories()
    cats.append({
        "id": "recycle_bin",
        "name": "Recycle Bin",
        "desc": "Files you've already deleted, sitting in the bin.",
        "paths": [],
        "needs_admin": False,
        "default_checked": True,
        "badge": "safe",
        "special": "recycle_bin",
    })
    return cats


class FileFeed:
    """Collects file names in worker threads and sends them to the screen
    in batches, so thousands of files don't freeze the window. Names are
    only shown, never saved. Safe to call add() from several threads at
    once (folders are cleaned two at a time)."""

    def __init__(self, send):
        self.send, self.lines, self.last = send, [], time.monotonic()
        self._lock = threading.Lock()

    def add(self, line):
        with self._lock:
            self.lines.append(line)
            if len(self.lines) >= 200 or time.monotonic() - self.last > 0.2:
                self._flush_locked()

    def flush(self):
        with self._lock:
            self._flush_locked()

    def _flush_locked(self):
        if self.lines:
            self.send("\n".join(self.lines))
            self.lines = []
        self.last = time.monotonic()


class LogBox:
    """A small read-only scrolling text area for status messages."""

    def __init__(self, parent, height=6):
        self.frame = ttk.Frame(parent, style="Card.TFrame")
        self.text = tk.Text(
            self.frame,
            height=height,
            state="disabled",
            wrap="word",
            font=Theme.FONT_MONO,
            bg=Theme.SURFACE,
            fg=Theme.TEXT,
            insertbackground=Theme.TEXT,
            relief="flat",
            borderwidth=1,
            highlightthickness=1,
            highlightbackground=Theme.BORDER,
            highlightcolor=Theme.BORDER,
            padx=8,
            pady=6,
        )
        scrollbar = ttk.Scrollbar(self.frame, command=self.text.yview)
        self.text.configure(yscrollcommand=scrollbar.set)
        self.text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

    def log(self, msg):
        try:
            self.text.configure(state="normal")
            self.text.insert("end", str(msg) + "\n")
            self.text.delete("1.0", "end-5000l")   # keep the last 5000 lines
            self.text.see("end")
            self.text.configure(state="disabled")
        except tk.TclError:
            pass   # the widget was destroyed (e.g. the language was switched)

    def pack(self, **kw):
        self.frame.pack(**kw)


class ScrollableFrame(ttk.Frame):
    """A vertically scrollable container. Put widgets in .inner."""

    def __init__(self, parent, height=260):
        super().__init__(parent)
        canvas = tk.Canvas(self, height=height, highlightthickness=0, bg=Theme.BG)
        scrollbar = ttk.Scrollbar(self, orient="vertical", command=canvas.yview)
        self.inner = ttk.Frame(canvas)
        self.inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=self.inner, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")


def elevated_relaunch_command():
    """What to run, with which arguments and from which folder, to start
    this app again with Administrator rights. Returns (program, arguments, folder).

    Windows can start an elevated ("runas") process in C:\\Windows\\System32 no
    matter which folder is asked for (reported for ShellExecute, and the
    folder argument is ignored in that case), so nothing here may depend on
    the current folder: the script is always passed by its FULL path. A
    relative one - e.g. after `python pc_cleaner.py` typed by hand - would
    not be found from System32. Arguments are quoted the way Windows
    expects, so a path with spaces or a trailing backslash survives.
    """
    if getattr(sys, "frozen", False):
        # Packaged .exe: sys.executable IS the app, argv[0] is just its own path.
        args = sys.argv[1:]
        folder = os.path.dirname(os.path.abspath(sys.executable))
    else:
        script = os.path.abspath(sys.argv[0])
        args = [script] + sys.argv[1:]
        folder = os.path.dirname(script)
    return sys.executable, subprocess.list2cmdline(args), folder


class CleanerApp:
    def __init__(self, root):
        self.root = root
        root.title(f"PC Cleaner v{__version__}")
        root.geometry("900x720")
        root.minsize(760, 580)
        apply_theme(root)

        # --- Safety net: part 1 of 2 ------------------------------------
        # Tkinter calls this automatically whenever an exception escapes
        # a widget callback (button click, timer, etc.) instead of that
        # exception propagating up and killing the whole app. Every
        # button in this app is protected by this from the moment the
        # window exists — see _handle_gui_exception below. (Part 2 is
        # _run_safely(), used for background-thread workers, since
        # exceptions in a thread never reach report_callback_exception.)
        self.root.report_callback_exception = self._handle_gui_exception

        self.categories = build_full_categories()
        self.category_vars = {}
        self.category_size_labels = {}
        self.category_sizes = {}
        self._free_before = None

        # Counts background jobs that are running right now, so the
        # language switch can wait until none is (it rebuilds the screen).
        self._jobs_lock = threading.Lock()
        self._active_jobs = 0

        # Background threads never touch Tk widgets directly (Tkinter is
        # not thread-safe). Instead they push (function, args) onto this
        # queue, and the main thread drains it on a timer. This is the
        # standard safe pattern — calling root.after() *from* a worker
        # thread is not reliable.
        self.ui_queue = queue.Queue()
        self._poll_after_id = self.root.after(50, self._poll_queue)

        self._build_ui()
        self.refresh_startup_items()

    def _handle_gui_exception(self, exc_type, exc_value, exc_tb):
        """Installed as Tkinter's report_callback_exception hook (see
        __init__). Tkinter calls this automatically whenever an
        exception escapes a widget callback instead of letting it
        crash the whole app. We log full details to error_log.py and
        show a small, calm notice — the window stays open and
        everything else keeps working.

        This is deliberately the ONLY place a bug in a button click can
        end up: no exception from a callback can skip this handler, so
        "the app just disappeared" should no longer happen from here.
        """
        tb_str = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        try:
            error_log.record("gui_callback", exc_value, tb_str)
        except Exception:
            pass
        messagebox.showwarning(translations.t("err.title"), translations.t("err.gui_body"))

    def _run_safely(self, fn, *args, **kwargs):
        """Safety net part 2 of 2 — wraps every background-thread worker
        (see threading.Thread(target=self._run_safely, args=(self.X_worker, ...))
        calls throughout this file). report_callback_exception (above)
        only catches exceptions in the main GUI thread; a bug inside a
        worker thread would otherwise just kill that thread silently —
        no crash, no message, the button simply never finishes and
        nothing tells you why. This makes that impossible: any
        exception is caught, logged to error_log.py with the worker's
        name attached, and reported through the same UI queue every
        worker already uses to talk to the main thread.
        """
        with self._jobs_lock:
            self._active_jobs += 1
        try:
            fn(*args, **kwargs)
        except Exception as exc:
            worker_name = getattr(fn, "__name__", str(fn))
            if worker_name == "_quick_clean_worker":
                # Don't leave the bar moving and the button locked.
                self._ui(self.quick_bar.stop)
                self._ui(lambda: self.quick_clean_btn.config(state="normal"))
            try:
                error_log.record(worker_name, exc)
            except Exception:
                pass
            self._ui(lambda: messagebox.showwarning(translations.t("err.title"), translations.t("err.worker_body")))
        finally:
            with self._jobs_lock:
                self._active_jobs -= 1

    def _ui(self, func, *args):
        """Call from any thread to safely run func(*args) on the main thread."""
        self.ui_queue.put((func, args))

    def _poll_queue(self):
        try:
            while True:
                func, args = self.ui_queue.get_nowait()
                func(*args)
        except queue.Empty:
            pass
        finally:
            # Always schedule the next poll, even if a queued callback
            # raised. Otherwise one failing callback would end this
            # timer for good: the error is reported by Tk's
            # report_callback_exception hook (_handle_gui_exception),
            # but every later UI update from a background worker -
            # re-enabling buttons, status text, scan sizes - would
            # silently never happen until the app is restarted. Any
            # callbacks still waiting in the queue run on the next tick.
            self._poll_after_id = self.root.after(50, self._poll_queue)

    def shutdown(self):
        """Stops the queue-polling timer. Call before destroying the root
        (the app itself does this automatically on window close)."""
        if self._poll_after_id is not None:
            try:
                self.root.after_cancel(self._poll_after_id)
            except tk.TclError:
                pass
            self._poll_after_id = None

    # ------------------------------------------------------------------
    # Overall layout
    # ------------------------------------------------------------------
    def _build_ui(self):
        header = tk.Frame(self.root, bg=Theme.BG)
        header.pack(fill="x", padx=16, pady=(14, 8))

        icon_badge = tk.Frame(header, bg=Theme.PRIMARY, width=38, height=38)
        icon_badge.pack(side="left", padx=(0, 10))
        icon_badge.pack_propagate(False)
        tk.Label(icon_badge, text="\u2728", bg=Theme.PRIMARY, fg=Theme.PRIMARY_TEXT, font=(Theme.FONT_FAMILY, 15)).pack(
            expand=True
        )

        title_frame = tk.Frame(header, bg=Theme.BG)
        title_frame.pack(side="left")
        tk.Label(title_frame, text="PC Cleaner", bg=Theme.BG, fg=Theme.TEXT, font=(Theme.FONT_FAMILY, 15, "bold")).pack(anchor="w")
        tk.Label(title_frame, text=translations.t("app.tagline", version=__version__), bg=Theme.BG, fg=Theme.TEXT_MUTED, font=Theme.FONT_MUTED).pack(anchor="w")

        drive_pill = tk.Frame(header, bg=Theme.SUCCESS_SOFT)
        drive_pill.pack(side="right", anchor="e")
        self.header_drive_label = tk.Label(
            drive_pill, text="", bg=Theme.SUCCESS_SOFT, fg=Theme.SUCCESS, font=(Theme.FONT_FAMILY, 10, "bold"),
            padx=12, pady=6,
        )
        self.header_drive_label.pack()
        self._refresh_header_drive_label()

        # Bangla <-> English switch (shows the language you would switch TO).
        ttk.Button(header, text=translations.t("lang.switch"), command=self.toggle_language).pack(
            side="right", padx=(0, 10)
        )

        ttk.Separator(self.root).pack(fill="x", padx=0, pady=(0, 2))

        notebook = ttk.Notebook(self.root)
        self.tab_quick = ttk.Frame(notebook)
        self.tab_junk = ttk.Frame(notebook)
        self.tab_browser = ttk.Frame(notebook)
        self.tab_startup = ttk.Frame(notebook)

        notebook.add(self.tab_quick, text=translations.t("tab.quick"))
        notebook.add(self.tab_junk, text=translations.t("tab.junk"))
        notebook.add(self.tab_browser, text=translations.t("tab.browser"))
        notebook.add(self.tab_startup, text=translations.t("tab.startup"))
        notebook.pack(fill="both", expand=True, padx=10, pady=(4, 10))

        self._build_quick_tab()
        self._build_junk_tab()
        self._build_browser_tab()
        self._build_startup_tab()

    def _refresh_header_drive_label(self):
        system_drive = os.environ.get("SYSTEMDRIVE", "C:") + "\\"
        usage = disk_space.get_free_space(system_drive)
        if usage:
            total, used, free = usage
            self.header_drive_label.config(text=translations.t(
                "header.drive", drive=system_drive,
                free=junk_cleaner.format_size(free), total=junk_cleaner.format_size(total),
            ))

    def toggle_language(self):
        """Switch between Bangla and English, remember the choice, and
        rebuild the screen. Waits while a background job is running,
        because those jobs report back to widgets that would be rebuilt.
        """
        with self._jobs_lock:
            busy = self._active_jobs > 0
        if busy:
            messagebox.showinfo("PC Cleaner", translations.t("lang.busy"))
            return
        new_lang = translations.other_language()
        translations.set_language(new_lang)
        try:
            settings.set_language(new_lang)
        except Exception:
            pass   # failing to remember the choice must never break the switch
        self._rebuild_ui()

    def _rebuild_ui(self):
        for widget in self.root.winfo_children():
            widget.destroy()
        self.category_vars = {}
        self.category_size_labels = {}
        self._build_ui()
        self.refresh_startup_items()

    # ------------------------------------------------------------------
    # Tab 1: Junk Cleanup
    # ------------------------------------------------------------------
    def _build_quick_tab(self):
        frame = self.tab_quick

        wrapper = tk.Frame(frame, bg=Theme.BG)
        wrapper.pack(fill="both", expand=True, padx=14, pady=14)

        card = tk.Frame(wrapper, bg=Theme.SURFACE, highlightbackground=Theme.SHADOW, highlightthickness=1)
        card.pack(fill="x", pady=(0, 6))
        tk.Frame(card, bg=Theme.PRIMARY, height=4).pack(fill="x")

        inner = tk.Frame(card, bg=Theme.SURFACE)
        inner.pack(fill="x", padx=32, pady=10)

        icon_circle = tk.Frame(inner, bg=Theme.PRIMARY_SOFT, width=44, height=44)
        icon_circle.pack(anchor="w", pady=(0, 4))
        icon_circle.pack_propagate(False)
        tk.Label(icon_circle, text="\U0001F9F9", bg=Theme.PRIMARY_SOFT, font=(Theme.FONT_FAMILY, 18)).pack(expand=True)

        tk.Label(
            inner, text=translations.t("quick.title"), bg=Theme.SURFACE, fg=Theme.TEXT,
            font=(Theme.FONT_FAMILY, 17, "bold"),
        ).pack(anchor="w")
        tk.Label(
            inner,
            text=translations.t("quick.desc"),
            bg=Theme.SURFACE, fg=Theme.TEXT_MUTED, font=Theme.FONT_BASE,
            justify="left", wraplength=560,
        ).pack(anchor="w", pady=(4, 8))

        self.quick_clean_btn = ttk.Button(
            inner, text=translations.t("quick.button"), style="Accent.TButton", command=self.quick_clean,
        )
        self.quick_clean_btn.pack(anchor="w", ipadx=20, ipady=10)

        self.quick_last_cleaned_label = tk.Label(
            inner, text="", bg=Theme.SURFACE, fg=Theme.TEXT_MUTED, font=Theme.FONT_MUTED,
        )
        self.quick_last_cleaned_label.pack(anchor="w", pady=(6, 0))

        self.quick_status_label = tk.Label(
            wrapper, text="", bg=Theme.BG, fg=Theme.SUCCESS,
            font=(Theme.FONT_FAMILY, 11, "bold"), justify="left", wraplength=560,
        )
        self.quick_status_label.pack(anchor="w", pady=(4, 0))

        # ── Diagnostic report (local text file the user can email) ───────
        ttk.Separator(wrapper).pack(fill="x", pady=(6, 4))
        ttk.Label(wrapper, text=translations.t("diag.title"), style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            wrapper, text=translations.t("diag.desc"), style="Muted.TLabel", wraplength=560, justify="left",
        ).pack(anchor="w")
        diag_row = ttk.Frame(wrapper)
        diag_row.pack(anchor="w", pady=6)
        self.diag_btn = ttk.Button(diag_row, text=translations.t("diag.button"), command=self.create_diagnostic_report)
        self.diag_btn.pack(side="left")
        self.diag_open_btn = ttk.Button(
            diag_row, text=translations.t("diag.open"), command=self.open_report_folder, state="disabled",
        )
        self.diag_open_btn.pack(side="left", padx=6)
        self.diag_status_label = ttk.Label(wrapper, text="", style="Muted.TLabel", wraplength=560, justify="left")
        self.diag_status_label.pack(anchor="w")

        # Live progress, shown once cleaning starts.
        self.quick_live = ttk.Frame(wrapper)
        self.quick_bar = ttk.Progressbar(self.quick_live, mode="determinate")
        self.quick_bar.pack(side="top", fill="x", pady=(0, 4))
        self.quick_count_label = ttk.Label(self.quick_live, text="", style="Total.TLabel")
        self.quick_count_label.pack(side="left")
        self.quick_file_label = ttk.Label(self.quick_live, text="", style="Muted.TLabel")
        self.quick_file_label.pack(side="left", padx=8)

        self._refresh_quick_last_cleaned()

    def create_diagnostic_report(self):
        self.diag_btn.config(state="disabled")
        self.diag_status_label.config(text=translations.t("diag.working"))
        threading.Thread(target=self._run_safely, args=(self._diagnostic_report_worker,), daemon=True).start()

    def _diagnostic_report_worker(self):
        path = diagnostic_report.generate(__version__, self.categories, translations.get_language())
        self._ui(self._diagnostic_report_done, path)

    def _diagnostic_report_done(self, path):
        self.diag_btn.config(state="normal")
        if path:
            self._last_report_path = path
            self.diag_status_label.config(text=translations.t("diag.done", path=path))
            self.diag_open_btn.config(state="normal")
        else:
            self.diag_status_label.config(text=translations.t("diag.failed"))

    def open_report_folder(self):
        folder = os.path.dirname(getattr(self, "_last_report_path", "") or diagnostic_report.default_folder())
        if hasattr(os, "startfile"):   # Windows only
            try:
                os.startfile(folder)
            except OSError:
                pass

    def _refresh_quick_last_cleaned(self):
        history = cleanup_history.read_history()
        if not history:
            self.quick_last_cleaned_label.config(text=translations.t("quick.never"))
            return
        last = history[-1]
        when = last.get("timestamp", "")
        freed = junk_cleaner.format_size(last.get("bytes_freed", 0))
        self.quick_last_cleaned_label.config(text=translations.t("quick.last", when=when, freed=freed))

    def quick_clean(self):
        if not messagebox.askyesno(translations.t("common.confirm"), translations.t("quick.confirm")):
            return
        self.quick_clean_btn.config(state="disabled")
        self.quick_live.pack(fill="x", pady=(6, 0), after=self.quick_status_label)
        self._show_quick_progress(0, 0, "")
        self.quick_status_label.config(text=translations.t("quick.cleaning"), fg=Theme.TEXT_MUTED)
        threading.Thread(target=self._run_safely, args=(self._quick_clean_worker,), daemon=True).start()

    def _quick_clean_worker(self):
        # Only the everyday-safe categories — same list the Junk Cleanup
        # tab shows with a green "Safe — daily cleanup" badge. Anything
        # marked "caution" (Windows Update Old Files, Crash Dumps,
        # Prefetch) is intentionally never touched here; those still
        # require a deliberate visit to the Junk Cleanup tab.
        safe_categories = [c for c in self.categories if c.get("badge") == "safe"]

        total_freed = 0
        cleaned_ids = []
        skipped_admin = []
        refused = []   # categories whose every folder was refused as protected

        runnable = []
        for cat in safe_categories:
            if cat.get("needs_admin") and not junk_cleaner.is_admin():
                skipped_admin.append(cat["name"])
                continue
            runnable.append(cat)

        # Every folder of every normal category goes into one list and is
        # cleaned two at a time (junk_cleaner.delete_many). The Recycle Bin
        # isn't a plain folder, so it's emptied afterwards.
        jobs, owners = [], []
        for cat in runnable:
            if cat.get("special") == "recycle_bin":
                continue
            for p in cat["paths"]:
                jobs.append((p, cat.get("file_filter")))
                owners.append(cat["id"])

        count, last = 0, 0.0
        count_lock = threading.Lock()   # tick() is called from two threads

        def tick(index, path):
            nonlocal count, last
            with count_lock:
                count += 1
                due = time.monotonic() - last > 0.05   # don't flood the window
                if due:
                    last = time.monotonic()
                    shown = count
            if due:
                self._ui(self._show_quick_progress, 0, shown, os.path.basename(path))

        summaries = junk_cleaner.delete_many(jobs, on_file=tick)
        by_category: dict[str, list] = {}
        for cat_id, summary in zip(owners, summaries, strict=True):
            by_category.setdefault(cat_id, []).append(summary)

        for cat in runnable:
            if cat.get("special") == "recycle_bin":
                self._ui(self._show_quick_progress, 0, count, translations.cat_name(cat))
                freed = junk_cleaner.get_recycle_bin_size()
                if junk_cleaner.empty_recycle_bin():
                    total_freed += freed
                    cleaned_ids.append(cat["id"])
                continue

            cat_summaries = by_category.get(cat["id"], [])
            refused_count = sum(1 for s in cat_summaries if s.get("refused"))
            if cat["paths"] and refused_count == len(cat["paths"]):
                refused.append(cat["name"])
                continue
            total_freed += sum(s["deleted_bytes"] for s in cat_summaries)
            cleaned_ids.append(cat["id"])

        self._ui(self._show_quick_progress, 100, count, "")
        self._ui(self._quick_clean_done, total_freed, cleaned_ids, skipped_admin, refused)


    def _show_quick_progress(self, percent, count, name):
        """percent below 100 means still working; 100 means finished."""
        if percent < 100:
            if str(self.quick_bar["mode"]) != "indeterminate":
                self.quick_bar.config(mode="indeterminate")
                self.quick_bar.start(15)
        else:
            self.quick_bar.stop()
            self.quick_bar.config(mode="determinate", value=100)
        self.quick_count_label.config(text=translations.t("quick.live", n=count))
        self.quick_file_label.config(text=name[:70])

    def _quick_clean_done(self, total_freed, cleaned_ids, skipped_admin, refused=()):
        self.quick_clean_btn.config(state="normal")

        logged = cleanup_history.log_cleanup({
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "categories": cleaned_ids,
            "bytes_freed": total_freed,
            "mode": "quick",
        })
        self._refresh_quick_last_cleaned()
        self._refresh_header_drive_label()

        message = translations.t("quick.done", freed=junk_cleaner.format_size(total_freed))
        if skipped_admin:
            message += translations.t("quick.skipped_admin", n=len(skipped_admin))
        if refused:
            message += translations.t("quick.refused", n=len(refused))
        if not logged:
            message += translations.t("quick.history_fail")

        self.quick_status_label.config(text=message, fg=(Theme.WARNING if (not logged or refused) else Theme.SUCCESS))

        # Junk Cleanup tab's own size numbers are now stale (some of the
        # same safe categories were just emptied) — rescan it quietly so
        # the two tabs stay consistent if the user switches over.
        self.scan_junk()

    def _build_junk_tab(self):
        frame = self.tab_junk

        if not junk_cleaner.is_admin():
            banner = tk.Frame(frame, bg=Theme.WARNING_BG, highlightbackground=Theme.WARNING_BG, highlightthickness=1)
            banner.pack(fill="x", padx=14, pady=(14, 0))
            tk.Label(
                banner,
                text=translations.t("junk.admin_banner"),
                bg=Theme.WARNING_BG,
                fg=Theme.WARNING,
                font=Theme.FONT_BASE,
                padx=12,
                pady=10,
            ).pack(side="left")
            ttk.Button(banner, text=translations.t("junk.restart_admin"), command=self.restart_as_admin).pack(
                side="right", padx=10, pady=8
            )

        scrollable = ScrollableFrame(frame, height=300)
        scrollable.pack(fill="both", expand=True, padx=14, pady=14)

        for cat in self.categories:
            card = tk.Frame(
                scrollable.inner,
                bg=Theme.SURFACE,
                highlightbackground=Theme.SHADOW,
                highlightthickness=1,
            )
            card.pack(fill="x", pady=5)
            row = tk.Frame(card, bg=Theme.SURFACE)
            row.pack(fill="x", padx=14, pady=12)

            var = tk.BooleanVar(value=cat.get("default_checked", True))
            self.category_vars[cat["id"]] = var
            cb = ttk.Checkbutton(row, variable=var)
            cb.pack(side="left")

            text_frame = tk.Frame(row, bg=Theme.SURFACE)
            text_frame.pack(side="left", fill="x", expand=True, padx=10)

            name_row = tk.Frame(text_frame, bg=Theme.SURFACE)
            name_row.pack(anchor="w", fill="x")

            name = translations.cat_name(cat)
            if cat.get("needs_admin"):
                name += translations.t("junk.needs_admin")
            tk.Label(name_row, text=name, bg=Theme.SURFACE, fg=Theme.TEXT, font=(Theme.FONT_FAMILY, 10, "bold")).pack(side="left")

            badge = cat.get("badge")
            if badge == "safe":
                tk.Label(
                    name_row, text=translations.t("badge.safe"),
                    bg=Theme.SUCCESS_SOFT, fg=Theme.SUCCESS, font=Theme.FONT_MUTED,
                ).pack(side="left", padx=(10, 0))
            elif badge == "caution":
                tk.Label(
                    name_row, text=translations.t("badge.caution"),
                    bg=Theme.WARNING_BG, fg=Theme.WARNING, font=Theme.FONT_MUTED,
                ).pack(side="left", padx=(10, 0))

            tk.Label(
                text_frame,
                text=translations.cat_desc(cat),
                bg=Theme.SURFACE,
                fg=Theme.TEXT_MUTED,
                font=Theme.FONT_MUTED,
                wraplength=520,
                justify="left",
            ).pack(anchor="w", pady=(3, 0))

            size_label = tk.Label(
                row, text="—", width=10, anchor="e", bg=Theme.SURFACE, fg=Theme.TEXT, font=(Theme.FONT_FAMILY, 10, "bold")
            )
            size_label.pack(side="right", padx=5)
            self.category_size_labels[cat["id"]] = size_label

        btn_row = ttk.Frame(frame)
        btn_row.pack(fill="x", padx=12, pady=(0, 12))
        self.scan_btn = ttk.Button(btn_row, text=translations.t("junk.scan"), command=self.scan_junk)
        self.scan_btn.pack(side="left")
        self.clean_btn = ttk.Button(btn_row, text=translations.t("junk.clean_selected"), style="Accent.TButton", command=self.clean_junk)
        self.clean_btn.pack(side="left", padx=8)
        self.total_label = ttk.Label(btn_row, text=translations.t("junk.total_none"), style="Total.TLabel")
        self.total_label.pack(side="right")

        self.junk_log = LogBox(frame, height=7)
        self.junk_log.pack(fill="both", expand=False, padx=12, pady=(0, 12))

        self.scan_junk()

    def scan_junk(self):
        self.scan_btn.config(state="disabled")
        threading.Thread(target=self._run_safely, args=(self._scan_junk_worker,), daemon=True).start()

    def _scan_junk_worker(self):
        total = 0
        for cat in self.categories:
            if cat.get("special") == "recycle_bin":
                size = junk_cleaner.get_recycle_bin_size()
            else:
                # Pass the category's file_filter so the scan counts only
                # what cleaning would really delete (e.g. Thumbnail Cache
                # removes thumbcache_* files, not the whole Explorer folder).
                file_filter = cat.get("file_filter")
                size = sum(junk_cleaner.get_dir_size(p, file_filter=file_filter) for p in cat["paths"])
            self.category_sizes[cat["id"]] = size
            total += size
            self._ui(self._update_category_size, cat["id"], size)
        self._ui(self._scan_done, total)

    def _update_category_size(self, cat_id, size):
        label = self.category_size_labels.get(cat_id)
        if label is None:
            return
        try:
            label.config(text=junk_cleaner.format_size(size))
        except tk.TclError:
            pass   # widget was destroyed by a language switch

    def _scan_done(self, total):
        startup_timing.mark_once("first scan finished")
        self.total_label.config(text=translations.t("junk.total", size=junk_cleaner.format_size(total)))
        self.scan_btn.config(state="normal")
        self.junk_log.log(translations.t("junk.scan_done"))

    def clean_junk(self):
        selected = [c for c in self.categories if self.category_vars[c["id"]].get()]
        if not selected:
            messagebox.showinfo(translations.t("common.nothing_selected"), translations.t("junk.select_one"))
            return
        if not messagebox.askyesno(translations.t("junk.confirm_title"), translations.t("junk.confirm_body", n=len(selected))):
            return
        self.clean_btn.config(state="disabled")
        system_drive = os.environ.get("SYSTEMDRIVE", "C:") + "\\"
        usage_before = disk_space.get_free_space(system_drive)
        self._free_before = usage_before[2] if usage_before else None
        threading.Thread(target=self._run_safely, args=(self._clean_junk_worker, selected,), daemon=True).start()

    def _clean_junk_worker(self, selected):
        total_freed = 0
        cleaned_ids = []
        log = lambda m: self._ui(self.junk_log.log, m)
        feed = FileFeed(log)

        # Categories that need Administrator are skipped (and said so)
        # before anything starts.
        runnable = []
        for cat in selected:
            if cat.get("needs_admin") and not junk_cleaner.is_admin():
                log(translations.t("junk.log.skip_admin", name=translations.cat_name(cat)))
                continue
            runnable.append(cat)

        # Every folder of every normal category goes into one list and is
        # cleaned two at a time (junk_cleaner.delete_many). While they run,
        # each removed file is shown with its category in front, because
        # two folders' files can be mixed together on screen.
        jobs, owners = [], []
        for cat in runnable:
            if cat.get("special") == "recycle_bin":
                continue
            for p in cat["paths"]:
                jobs.append((p, cat.get("file_filter")))
                owners.append(cat)
        names = [translations.cat_name(c) for c in owners]

        def show_file(index, path):
            feed.add(f"  ✓ [{names[index]}] {os.path.relpath(path, jobs[index][0])}")

        summaries = junk_cleaner.delete_many(jobs, log=log, on_file=show_file)
        feed.flush()
        by_category: dict[str, list] = {}
        for owner, summary in zip(owners, summaries, strict=True):
            by_category.setdefault(owner["id"], []).append(summary)

        # Then the results, one category at a time in the usual order.
        for cat in runnable:
            if cat.get("special") == "recycle_bin":
                freed = junk_cleaner.get_recycle_bin_size()
                if junk_cleaner.empty_recycle_bin():
                    total_freed += freed
                    cleaned_ids.append(cat["id"])
                    log(translations.t("junk.log.bin_emptied"))
                else:
                    log(translations.t("junk.log.bin_failed"))
                continue

            name = translations.cat_name(cat)
            log("▶ " + name)
            cat_freed = 0
            refused_count = 0
            for path, summary in zip(cat["paths"], by_category.get(cat["id"], []), strict=True):
                cat_freed += summary["deleted_bytes"]
                if summary.get("refused"):
                    refused_count += 1
                for f in summary["skipped"]:
                    feed.add("  ⚠ " + os.path.relpath(f, path))
            feed.flush()

            if cat["paths"] and refused_count == len(cat["paths"]):
                log(translations.t("junk.log.protected", name=name))
                continue

            total_freed += cat_freed
            cleaned_ids.append(cat["id"])
            log(translations.t("junk.log.freed", name=name, size=junk_cleaner.format_size(cat_freed)))

        self._ui(self._clean_done, total_freed, cleaned_ids)

    def _clean_done(self, total_freed, cleaned_ids):
        self.junk_log.log(translations.t("junk.log.done", size=junk_cleaner.format_size(total_freed)))
        self.clean_btn.config(state="normal")
        logged = cleanup_history.log_cleanup({
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "categories": cleaned_ids,
            "bytes_freed": total_freed,
            "mode": "manual",
        })
        if not logged:
            self.junk_log.log(translations.t("junk.log.history_fail"))

        system_drive = os.environ.get("SYSTEMDRIVE", "C:") + "\\"

        if self._free_before is not None:
            usage_after = disk_space.get_free_space(system_drive)
            free_after = usage_after[2] if usage_after else None

            summary_lines = [translations.t("junk.summary.freed", size=junk_cleaner.format_size(total_freed))]
            if free_after is not None:
                actual_gain = free_after - self._free_before
                summary_lines.append("")
                summary_lines.append(translations.t("junk.summary.drive", drive=system_drive))
                summary_lines.append(translations.t("junk.summary.before", size=junk_cleaner.format_size(self._free_before)))
                summary_lines.append(translations.t("junk.summary.after", size=junk_cleaner.format_size(free_after)))
                summary_lines.append(translations.t("junk.summary.gained", size=junk_cleaner.format_size(max(actual_gain, 0))))
                self.junk_log.log(translations.t(
                    "junk.log.space", drive=system_drive,
                    before=junk_cleaner.format_size(self._free_before), after=junk_cleaner.format_size(free_after),
                ))

            messagebox.showinfo(translations.t("junk.complete_title"), "\n".join(summary_lines))
            self._refresh_header_drive_label()

        self._free_before = None
        self.scan_junk()

    def restart_as_admin(self):
        """Re-launches this app with elevated privileges.

        ShellExecuteW with "runas" shows a UAC prompt and returns
        immediately — before the user has clicked Yes or No — so its
        return value only tells us whether the launch *request* was
        accepted by the OS (> 32 means ok), not whether the user
        approved the UAC dialog.

        Strategy:
          1. Hide this window so it doesn't sit behind the UAC dialog.
          2. Fire ShellExecuteW.
          3. If the call itself failed (return <= 32), restore the window
             and show an error — nothing was launched.
          4. If the call succeeded, wait briefly to give the UAC dialog
             time to appear, then destroy this window.  If the user
             cancels UAC, the new elevated process simply never starts —
             the user is left with nothing, which is acceptable because
             they can reopen the app normally.  We don't try to detect
             the UAC outcome (that would require waiting on hProcess via
             ShellExecuteEx, adding significant complexity for marginal
             benefit on a personal tool).
        """
        try:
            import ctypes
            program, params, folder = elevated_relaunch_command()
            self.root.withdraw()   # hide before UAC so we don't sit behind it
            ret = ctypes.windll.shell32.ShellExecuteW(
                None, "runas", program, params, folder, 1
            )
            if ret <= 32:
                # Launch request rejected by the OS (not a UAC cancel —
                # those never reach here). Restore the window and report.
                self.root.deiconify()
                messagebox.showerror(translations.t("common.error"), translations.t("admin.restart_fail", code=ret))
            else:
                # Request accepted — UAC dialog is (or will be) showing.
                # Give it 300 ms to appear, then close this instance.
                self.root.after(300, lambda: (self.shutdown(), self.root.destroy()))
        except Exception as e:
            self.root.deiconify()
            messagebox.showerror(translations.t("common.error"), translations.t("admin.restart_exc", err=e))

    # ------------------------------------------------------------------
    # Tab 2: Browser & Network
    # ------------------------------------------------------------------
    def _build_browser_tab(self):
        frame = self.tab_browser
        ttk.Label(frame, text=translations.t("br.history_title"), style="Section.TLabel").pack(anchor="w", padx=10, pady=(10, 0))
        ttk.Label(
            frame,
            text=translations.t("br.history_desc"),
            style="Muted.TLabel", wraplength=760, justify="left",
        ).pack(anchor="w", padx=10)

        self.browser_status_label = ttk.Label(frame, text=translations.t("br.status_initial"))
        self.browser_status_label.pack(anchor="w", padx=10, pady=5)

        btn_frame = ttk.Frame(frame)
        btn_frame.pack(anchor="w", padx=10, pady=5)
        ttk.Button(btn_frame, text=translations.t("br.check"), command=self.check_browser_status).pack(side="left")
        self.clear_history_btn = ttk.Button(btn_frame, text=translations.t("br.clear"), style="Accent.TButton", command=self.clear_history, state="disabled")
        self.clear_history_btn.pack(side="left", padx=5)

        ttk.Separator(frame).pack(fill="x", padx=10, pady=10)
        ttk.Label(frame, text=translations.t("br.network_title"), style="Section.TLabel").pack(anchor="w", padx=10)
        ttk.Label(frame, text=translations.t("br.network_desc"), style="Muted.TLabel").pack(anchor="w", padx=10)
        ttk.Button(frame, text=translations.t("br.flush"), command=self.flush_dns).pack(anchor="w", padx=10, pady=5)

        ttk.Separator(frame).pack(fill="x", padx=10, pady=10)
        self.browser_log = LogBox(frame, height=8)
        self.browser_log.pack(fill="both", expand=True, padx=10, pady=10)

    def check_browser_status(self):
        threading.Thread(target=self._run_safely, args=(self._check_browser_status_worker,), daemon=True).start()

    def _check_browser_status_worker(self):
        profiles = browser_cleaner.get_browser_profiles()
        lines = []
        running_any = False
        for label, (browser_name, path) in profiles.items():
            count = browser_cleaner.get_history_entry_count(path)
            running = browser_cleaner.is_browser_running(browser_name)
            if running:
                running_any = True
            status = translations.t("br.running") if running else ""
            lines.append(translations.t("br.entry", label=label, count=count, status=status))
        if not profiles:
            lines.append(translations.t("br.none"))
        self._ui(self._update_browser_status, "\n".join(lines), running_any, bool(profiles))

    def _update_browser_status(self, text, running_any, has_profiles):
        self.browser_status_label.config(text=text)
        self.clear_history_btn.config(state=("normal" if has_profiles and not running_any else "disabled"))

    def clear_history(self):
        if not messagebox.askyesno(translations.t("common.confirm"), translations.t("br.confirm")):
            return
        threading.Thread(target=self._run_safely, args=(self._clear_history_worker,), daemon=True).start()

    def _clear_history_worker(self):
        log = lambda m: self._ui(self.browser_log.log, m)
        profiles = browser_cleaner.get_browser_profiles()
        for label, (browser_name, path) in profiles.items():
            if browser_cleaner.is_browser_running(browser_name):
                log(translations.t("br.log.skip", label=label))
                continue
            try:
                ok = browser_cleaner.clear_browsing_history(path, lambda m, n=label: log(f"[{n}] {m}"))
            except Exception as exc:   # one profile's unexpected problem must not stop the others
                error_log.record(f"clear_history:{label}", exc)
                ok = False
            log(translations.t("br.log.result", label=label, result=translations.t("common.done" if ok else "common.failed")))
        self._ui(self.check_browser_status)

    def flush_dns(self):
        log = lambda m: self._ui(self.browser_log.log, m)
        threading.Thread(target=self._run_safely, args=(browser_cleaner.flush_dns, log), daemon=True).start()


    # ------------------------------------------------------------------
    # Tab 3: Startup Manager
    # ------------------------------------------------------------------
    def _build_startup_tab(self):
        frame = self.tab_startup
        ttk.Label(frame, text=translations.t("st.desc1"), style="Muted.TLabel").pack(anchor="w", padx=10, pady=(10, 0))
        ttk.Label(frame, text=translations.t("st.desc2"), style="Muted.TLabel").pack(anchor="w", padx=10)

        btn_row = ttk.Frame(frame)
        btn_row.pack(anchor="w", padx=10, pady=5)
        ttk.Button(btn_row, text=translations.t("st.refresh"), command=self.refresh_startup_items).pack(side="left")
        ttk.Button(btn_row, text=translations.t("st.disable"), command=self.disable_selected_startup).pack(side="left", padx=5)
        ttk.Button(btn_row, text=translations.t("st.enable"), command=self.enable_selected_startup).pack(side="left")

        columns = ("name", "source", "status")
        self.startup_tree = ttk.Treeview(frame, columns=columns, show="headings", height=9, selectmode="extended")
        for col, label in zip(columns, (translations.t("st.col.name"), translations.t("st.col.location"), translations.t("st.col.status")), strict=True):
            self.startup_tree.heading(col, text=label)
        self.startup_tree.pack(fill="both", expand=True, padx=10, pady=5)

        self.startup_log = LogBox(frame, height=4)
        self.startup_log.pack(fill="both", expand=False, padx=10, pady=(0, 10))
        self.startup_items = []

    def refresh_startup_items(self):
        threading.Thread(target=self._run_safely, args=(self._refresh_startup_worker,), daemon=True).start()

    def _refresh_startup_worker(self):
        items = startup_manager.list_startup_items()
        self._ui(self._show_startup_items, items)

    def _show_startup_items(self, items):
        self.startup_items = items
        self.startup_tree.delete(*self.startup_tree.get_children())
        for idx, item in enumerate(items):
            status = translations.t("st.enabled") if item["enabled"] else translations.t("st.disabled")
            self.startup_tree.insert("", "end", iid=str(idx), values=(item["name"], item["source"], status))
        self.startup_log.log(translations.t("st.found", n=len(items)))

    def _selected_startup_items(self):
        sel = self.startup_tree.selection()
        return [self.startup_items[int(i)] for i in sel]

    def disable_selected_startup(self):
        items = [i for i in self._selected_startup_items() if i["enabled"]]
        if not items:
            messagebox.showinfo(translations.t("common.nothing_selected"), translations.t("st.select_enabled"))
            return
        threading.Thread(target=self._run_safely, args=(self._disable_startup_worker, items,), daemon=True).start()

    def _disable_startup_worker(self, items):
        log = lambda m: self._ui(self.startup_log.log, m)
        for item in items:
            ok = startup_manager.disable_startup_item(item, log)
            log(translations.t("st.log.result", name=item["name"], result=translations.t("st.res.disabled" if ok else "common.failed")))
        self._ui(self.refresh_startup_items)

    def enable_selected_startup(self):
        items = [i for i in self._selected_startup_items() if not i["enabled"]]
        if not items:
            messagebox.showinfo(translations.t("common.nothing_selected"), translations.t("st.select_disabled"))
            return
        threading.Thread(target=self._run_safely, args=(self._enable_startup_worker, items,), daemon=True).start()

    def _enable_startup_worker(self, items):
        log = lambda m: self._ui(self.startup_log.log, m)
        for item in items:
            ok = startup_manager.enable_startup_item(item, log)
            log(translations.t("st.log.result", name=item["name"], result=translations.t("st.res.enabled" if ok else "common.failed")))
        self._ui(self.refresh_startup_items)


# ---------------------------------------------------------------------------
# Headless auto-clean, used by the scheduled task (no window, no prompts)
# ---------------------------------------------------------------------------

def run_auto_clean():
    """Headless CLI entry point (python pc_cleaner.py --auto-clean) -
    for anyone who schedules this flag themselves (e.g. via their own
    Task Scheduler entry). There is no in-app scheduler or shutdown
    auto-clean any more.

    Hardened so one category's failure
    can't take down the rest of the run, and nothing here fails
    silently — this runs with no console attached (pythonw / Task
    Scheduler), so without logging to error_log, a bug here would be
    completely invisible with no trace anywhere.
    """
    try:
        categories = build_full_categories()
        total_freed = 0
        cleaned_ids = []

        for cat in categories:
            try:
                if not cat.get("default_checked", True):
                    continue
                if cat.get("needs_admin") and not junk_cleaner.is_admin():
                    continue

                if cat.get("special") == "recycle_bin":
                    freed = junk_cleaner.get_recycle_bin_size()
                    if junk_cleaner.empty_recycle_bin():
                        total_freed += freed
                        cleaned_ids.append(cat["id"])
                    continue

                file_filter = cat.get("file_filter")
                for p in cat["paths"]:
                    summary = junk_cleaner.delete_dir_contents(p, file_filter=file_filter)
                    total_freed += summary["deleted_bytes"]
                cleaned_ids.append(cat["id"])
            except Exception as exc:
                try:
                    error_log.record(f"run_auto_clean:{cat.get('id', '?')}", exc)
                except Exception:
                    pass
                continue   # one category's bug must not stop the rest

        cleanup_history.log_cleanup({
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "categories": cleaned_ids,
            "bytes_freed": total_freed,
            "mode": "auto",
        })
    except Exception as exc:
        try:
            error_log.record("run_auto_clean", exc)
        except Exception:
            pass


def main():
    if "--auto-clean" in sys.argv:
        run_auto_clean()
        return
    try:
        translations.set_language(settings.get_language())
    except Exception:
        pass   # fall back to the default language rather than not starting
    root = tk.Tk()
    startup_timing.mark("window created")
    try:
        app = CleanerApp(root)
    except Exception as exc:
        # This happens before CleanerApp has installed its own safety
        # net (report_callback_exception is set inside __init__), so it
        # needs its own catch — otherwise a startup bug means the app
        # silently never opens, which is the worst failure mode for
        # someone who isn't a coder: no window, no message, no clue.
        try:
            error_log.record("startup", exc)
        except Exception:
            pass
        try:
            messagebox.showerror(
                translations.t("err.start_title"),
                translations.t("err.start_body", kind=type(exc).__name__, err=exc),
            )
        except Exception:
            pass
        root.destroy()
        return
    startup_timing.mark("screen built")
    root.after_idle(lambda: startup_timing.mark("window shown"))
    root.protocol("WM_DELETE_WINDOW", lambda: (app.shutdown(), root.destroy()))
    root.mainloop()


if __name__ == "__main__":
    main()
