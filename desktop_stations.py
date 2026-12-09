"""Read-only view of the stations published in Radio VI."""

import sqlite3
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageTk


BACKGROUND = "#211925"
FIELD = "#302438"
BORDER = "#6e536b"
FOCUS = "#ff9fc9"
TEXT = "#fff8f8"
SOFT = "#efe1e9"
SECTIONS = {"radio": "Radio", "extra": "Extra Radio", "demand": "Bajo Demanda"}


class StationsPanel:
    def __init__(self, radio, manager):
        self.radio = radio
        self.manager = manager
        self.px = radio.px
        self.window = tk.Toplevel(radio.window, bg=BACKGROUND)
        self.window.withdraw()
        self.window.title("Gestionar emisoras · Radio VI")
        self.window.transient(radio.window)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", lambda _: self.close())
        self.summary = tk.StringVar(self.window)
        self.body_type = (radio.family, -self.px(17))
        self.button_type = (radio.family, -self.px(18), "bold")
        self.build()
        self.show_published()
        self.position_window()
        self.window.deiconify()
        self.published_list.focus_set()

    def position_window(self):
        self.window.update_idletasks()
        screen_width = self.window.winfo_screenwidth()
        screen_height = self.window.winfo_screenheight()
        width = min(max(self.px(752), self.window.winfo_reqwidth()), screen_width - self.px(24))
        height = min(max(self.px(576), self.window.winfo_reqheight()), screen_height - self.px(76))
        left = self.radio.window.winfo_rootx() + (self.radio.window.winfo_width() - width) // 2
        top = self.radio.window.winfo_rooty() + (self.radio.window.winfo_height() - height) // 2
        left = max(0, min(left, screen_width - width))
        top = max(0, min(top, screen_height - height - self.px(52)))
        self.window.geometry(f"{width}x{height}+{left}+{top}")
        self.window.minsize(min(width, self.px(560)), min(height, self.px(360)))

    def build(self):
        pad = self.px
        outer = tk.Frame(self.window, bg=BACKGROUND, padx=pad(23), pady=pad(17))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(2, weight=1)

        header = tk.Frame(outer, bg=BACKGROUND)
        header.grid(row=0, column=0, sticky="ew")
        tk.Label(header, text="GESTIONAR EMISORAS", bg=BACKGROUND, fg=TEXT, bd=0,
                 font=(self.radio.family, -pad(29), "bold")).pack(side="left")
        if self.radio.logo:
            logo = self.radio.logo.copy()
            logo.thumbnail((pad(117), pad(39)), Image.Resampling.LANCZOS)
            self.header_logo = ImageTk.PhotoImage(logo, master=self.window)
            tk.Label(header, image=self.header_logo, bg=BACKGROUND, bd=0).pack(side="right")

        tk.Label(outer, textvariable=self.summary, bg=BACKGROUND, fg=SOFT, bd=0, font=self.body_type).grid(
            row=1, column=0, sticky="w", pady=(pad(9), pad(12)))

        table = tk.Frame(outer, bg=BORDER, padx=1, pady=1)
        table.grid(row=2, column=0, sticky="nsew")
        style = ttk.Style(self.window)
        style.theme_use("clam")
        style.configure("RadioStations.Treeview", font=self.body_type, background=FIELD, fieldbackground=FIELD,
                        foreground=TEXT, borderwidth=0, rowheight=pad(26))
        style.map("RadioStations.Treeview", background=[("selected", "#ffd4e5")], foreground=[("selected", BACKGROUND)])
        style.configure("RadioStations.Treeview.Heading", font=self.button_type, background="#382735", foreground=TEXT,
                        borderwidth=0, relief="flat", padding=pad(3))
        style.configure("RadioStations.Vertical.TScrollbar", background=BORDER, troughcolor=FIELD,
                        borderwidth=0, arrowcolor=TEXT, gripcount=0, arrowsize=pad(12))

        self.published_list = ttk.Treeview(table, columns=("count",), show="tree headings", selectmode="browse",
                                          style="RadioStations.Treeview")
        self.published_list.heading("#0", text="Emisora", anchor="w")
        self.published_list.heading("count", text="Pistas", anchor="w")
        self.published_list.column("#0", width=pad(415), minwidth=pad(200))
        self.published_list.column("count", width=pad(90), minwidth=pad(52), stretch=False)
        self.published_list.tag_configure("section", background="#382735", foreground="#ffc9df", font=self.button_type)
        scrollbar = ttk.Scrollbar(table, orient="vertical", command=self.published_list.yview,
                                  style="RadioStations.Vertical.TScrollbar")
        self.published_list.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.published_list.pack(side="left", fill="both", expand=True)

        close = tk.Button(outer, text="Cerrar", command=self.close, font=self.button_type, bd=0, relief="flat",
                          highlightthickness=1, highlightcolor=FOCUS, padx=pad(10), pady=pad(4), takefocus=True)
        close.controller_icon = ""
        self.radio.style_button(close, True, primary=False)
        close.bind("<Return>", lambda _: self.close())
        close.grid(row=3, column=0, sticky="w", pady=(pad(12), 0))

    def show_published(self):
        try:
            stations = self.manager.list_published_stations()
        except (OSError, sqlite3.Error, ValueError):
            self.summary.set("No se pudo consultar la lista de emisoras publicadas.")
            return

        self.published_list.delete(*self.published_list.get_children())
        for key, title in SECTIONS.items():
            self.published_list.insert("", "end", iid=key, text=title, open=True, tags=("section",))
        for station in stations:
            self.published_list.insert(station["section"], "end", text=station["title"], values=(len(station["tracks"]),))
        count = len(stations)
        self.summary.set(f"{count} emisora publicada" if count == 1 else f"{count} emisoras publicadas")

    def close(self):
        self.radio.stations_panel = None
        self.window.destroy()
        self.radio.stations_button.focus_set()
        return True
