"""Infomap Validation Platform.

A single-window desktop applet for checking how stable Infomap's community
detection is on a given network: run it N times (each with a different
random seed) and look at how the codelength, runtime, and number of
detected modules vary across those runs.
"""

from __future__ import annotations

import os
import queue
import random
import threading
import time
import tkinter as tk
from dataclasses import dataclass, field
from tkinter import filedialog, messagebox, ttk

import infomap

try:
    from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
    from matplotlib.figure import Figure

    HAS_MATPLOTLIB = True
except ImportError:
    HAS_MATPLOTLIB = False

NETWORK_FILETYPES = [
    ("Network files", "*.net *.pajek *.txt"),
    ("All files", "*.*"),
]


@dataclass
class TrialResults:
    codelengths: list[float] = field(default_factory=list)
    runtimes: list[float] = field(default_factory=list)
    num_modules: list[int] = field(default_factory=list)


def run_trials(path: str, num_trials: int, on_trial_done) -> TrialResults:
    """Run Infomap `num_trials` times on `path`, each with a fresh seed."""
    results = TrialResults()
    for trial in range(num_trials):
        seed = random.randint(1, 2**31 - 1)
        im = infomap.Infomap(f"--silent --seed {seed}")
        start = time.perf_counter()
        im.read_file(path)
        im.run()
        elapsed = time.perf_counter() - start

        results.codelengths.append(im.codelength)
        results.runtimes.append(elapsed)
        results.num_modules.append(im.num_top_modules)
        on_trial_done(trial + 1, num_trials)
    return results


class ValidationApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Infomap Validation Platform")
        self.geometry("900x700")
        self.minsize(700, 550)

        self.networks: dict[str, str] = {}  # display name -> file path
        self.results: dict[str, TrialResults] = {}
        self._queue: queue.Queue = queue.Queue()
        self._worker: threading.Thread | None = None

        self._build_layout()
        if not HAS_MATPLOTLIB:
            messagebox.showwarning(
                "matplotlib not found",
                "matplotlib is not installed in this environment, so results "
                "will be shown as text summaries instead of histograms.\n\n"
                "Install it with: pip install matplotlib",
            )

    # ---- UI construction -------------------------------------------------

    def _build_layout(self) -> None:
        controls = ttk.Frame(self, padding=10)
        controls.pack(side=tk.TOP, fill=tk.X)

        ttk.Button(controls, text="Add Network(s)...", command=self._add_networks).pack(
            side=tk.LEFT
        )
        ttk.Button(controls, text="Remove Selected", command=self._remove_selected).pack(
            side=tk.LEFT, padx=(5, 15)
        )

        ttk.Label(controls, text="Trials:").pack(side=tk.LEFT)
        self.trials_var = tk.IntVar(value=20)
        ttk.Spinbox(
            controls, from_=1, to=1000, width=6, textvariable=self.trials_var
        ).pack(side=tk.LEFT, padx=(5, 15))

        self.run_button = ttk.Button(controls, text="Run Validation", command=self._on_run)
        self.run_button.pack(side=tk.LEFT)

        lists_frame = ttk.Frame(self, padding=(10, 0))
        lists_frame.pack(side=tk.TOP, fill=tk.X)

        ttk.Label(lists_frame, text="Loaded networks:").pack(anchor=tk.W)
        self.network_listbox = tk.Listbox(lists_frame, height=4, selectmode=tk.EXTENDED)
        self.network_listbox.pack(fill=tk.X)

        status_frame = ttk.Frame(self, padding=10)
        status_frame.pack(side=tk.TOP, fill=tk.X)

        self.status_var = tk.StringVar(value="Add one or more networks to begin.")
        ttk.Label(status_frame, textvariable=self.status_var).pack(side=tk.LEFT)

        self.progress = ttk.Progressbar(status_frame, mode="determinate")
        self.progress.pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(15, 0))

        view_frame = ttk.Frame(self, padding=(10, 0))
        view_frame.pack(side=tk.TOP, fill=tk.X)

        ttk.Label(view_frame, text="Showing results for:").pack(side=tk.LEFT)
        self.view_var = tk.StringVar()
        self.view_combo = ttk.Combobox(
            view_frame, textvariable=self.view_var, state="readonly"
        )
        self.view_combo.pack(side=tk.LEFT, padx=5)
        self.view_combo.bind("<<ComboboxSelected>>", lambda _e: self._render_results())

        self.results_frame = ttk.Frame(self, padding=10)
        self.results_frame.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        if HAS_MATPLOTLIB:
            self.figure = Figure(figsize=(9, 4))
            self.ax_codelength = self.figure.add_subplot(131)
            self.ax_runtime = self.figure.add_subplot(132)
            self.ax_modules = self.figure.add_subplot(133)
            self.canvas = FigureCanvasTkAgg(self.figure, master=self.results_frame)
            self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        else:
            self.summary_text = tk.Text(self.results_frame, wrap=tk.WORD)
            self.summary_text.pack(fill=tk.BOTH, expand=True)

    # ---- network list management ------------------------------------------

    def _add_networks(self) -> None:
        paths = filedialog.askopenfilenames(
            title="Select network file(s)", filetypes=NETWORK_FILETYPES
        )
        for path in paths:
            name = os.path.basename(path)
            if name in self.networks:
                continue
            self.networks[name] = path
            self.network_listbox.insert(tk.END, name)
        self._update_status()

    def _remove_selected(self) -> None:
        for index in reversed(self.network_listbox.curselection()):
            name = self.network_listbox.get(index)
            self.network_listbox.delete(index)
            self.networks.pop(name, None)
            self.results.pop(name, None)
        self._refresh_view_options()
        self._update_status()

    def _update_status(self) -> None:
        if not self.networks:
            self.status_var.set("Add one or more networks to begin.")
        else:
            self.status_var.set(f"{len(self.networks)} network(s) loaded. Ready to run.")

    # ---- running trials -----------------------------------------------------

    def _on_run(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        if not self.networks:
            messagebox.showinfo("No networks", "Add at least one network first.")
            return

        num_trials = self.trials_var.get()
        if num_trials < 1:
            messagebox.showinfo("Invalid trial count", "Number of trials must be at least 1.")
            return

        self.run_button.state(["disabled"])
        self._worker = threading.Thread(
            target=self._worker_run, args=(dict(self.networks), num_trials), daemon=True
        )
        self._worker.start()
        self.after(100, self._drain_queue)

    def _worker_run(self, networks: dict[str, str], num_trials: int) -> None:
        for name, path in networks.items():
            def report(done: int, total: int, name: str = name) -> None:
                self._queue.put(("progress", name, done, total))

            try:
                results = run_trials(path, num_trials, report)
                self._queue.put(("network_done", name, results))
            except Exception as exc:  # surfaced to the user, not swallowed
                self._queue.put(("error", name, str(exc)))
        self._queue.put(("all_done", None, None))

    def _drain_queue(self) -> None:
        try:
            while True:
                item = self._queue.get_nowait()
                self._handle_queue_item(item)
        except queue.Empty:
            pass
        if self._worker is not None and self._worker.is_alive():
            self.after(100, self._drain_queue)
        else:
            self.run_button.state(["!disabled"])

    def _handle_queue_item(self, item) -> None:
        kind = item[0]
        if kind == "progress":
            _, name, done, total = item
            self.progress["maximum"] = total
            self.progress["value"] = done
            self.status_var.set(f"Running '{name}': trial {done}/{total}")
        elif kind == "network_done":
            _, name, results = item
            self.results[name] = results
            self._refresh_view_options()
            if not self.view_var.get():
                self.view_var.set(name)
            self._render_results()
        elif kind == "error":
            _, name, message = item
            messagebox.showerror("Error running Infomap", f"'{name}': {message}")
        elif kind == "all_done":
            self.status_var.set("Done.")
            self.progress["value"] = 0

    def _refresh_view_options(self) -> None:
        names = list(self.results.keys())
        self.view_combo["values"] = names
        if self.view_var.get() not in names:
            self.view_var.set(names[0] if names else "")

    # ---- rendering ------------------------------------------------------

    def _render_results(self) -> None:
        name = self.view_var.get()
        results = self.results.get(name)
        if results is None:
            return

        if HAS_MATPLOTLIB:
            self._render_histograms(name, results)
        else:
            self._render_text_summary(name, results)

    def _render_histograms(self, name: str, results: TrialResults) -> None:
        for ax in (self.ax_codelength, self.ax_runtime, self.ax_modules):
            ax.clear()

        self.ax_codelength.hist(results.codelengths, bins="auto", color="#4C72B0")
        self.ax_codelength.set_title("Codelength")

        self.ax_runtime.hist(results.runtimes, bins="auto", color="#55A868")
        self.ax_runtime.set_title("Runtime (s)")

        self.ax_modules.hist(results.num_modules, bins="auto", color="#C44E52")
        self.ax_modules.set_title("Detected modules")

        self.figure.suptitle(f"{name} — {len(results.codelengths)} trials")
        self.figure.tight_layout()
        self.canvas.draw()

    def _render_text_summary(self, name: str, results: TrialResults) -> None:
        def stats(values):
            return f"min={min(values):.4f}  max={max(values):.4f}  mean={sum(values) / len(values):.4f}"

        self.summary_text.delete("1.0", tk.END)
        self.summary_text.insert(
            tk.END,
            f"{name} — {len(results.codelengths)} trials\n\n"
            f"Codelength: {stats(results.codelengths)}\n"
            f"Runtime (s): {stats(results.runtimes)}\n"
            f"Detected modules: {stats(results.num_modules)}\n",
        )


if __name__ == "__main__":
    app = ValidationApp()
    app.mainloop()
