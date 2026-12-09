"""Windows control panel for the Radio VI server and public tunnel."""

import argparse
import ctypes
from email.errors import HeaderParseError
from email.headerregistry import Address
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from queue import Empty, SimpleQueue
import sqlite3
import sys
from threading import Thread
import tkinter as tk
from tkinter import font, messagebox, simpledialog
from urllib.parse import quote, urlencode
import webbrowser

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps, ImageTk

from desktop_stations import StationsPanel
from managed_stations import ManagedStations
from radio_accounts import AccountStore, username_key, valid_pin


WIDTH, HEIGHT = 536, 405
STATUS_INTERVAL_MS = 6000
STATUS_STYLE = {
    "checking": ("Comprobando", "#b6adba"),
    "starting": ("Encendiendo", "#ffc895"),
    "stopping": ("Apagando", "#ffc895"),
    "online": ("En línea", "#a7edc1"),
    "local": ("Solo en local", "#ffc895"),
    "offline": ("Apagada", "#d8c6ce"),
    "error": ("Sin confirmar", "#ffa9b4"),
}
PILL = "#211925"
TEXT = "#fff8f8"
SUBTITLE = "#efe1e9"
FOCUS = "#ff9fc9"
FIELD = "#302438"
FIELD_BORDER = "#6e536b"
ACCOUNT_ERRORS = (ValueError, OSError, sqlite3.Error)


def find_project(explicit=None):
    executable_dir = Path(sys.executable).resolve().parent
    source_dir = executable_dir if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    candidates = [explicit] if explicit else [source_dir, source_dir.parent, Path.cwd()]
    for candidate in candidates:
        candidate = candidate.resolve()
        if (candidate / "Lanzar Radio VI.py").is_file() and (candidate / "serve.py").is_file():
            return candidate
    raise FileNotFoundError("Abre el ejecutable desde la carpeta de Radio VI o desde su carpeta dist.")


def load_controller(project):
    spec = spec_from_file_location("radio_vi_service", project / "Lanzar Radio VI.py")
    if spec is None or spec.loader is None:
        raise ImportError("No se pudo cargar el lanzador de Radio VI.")
    controller = module_from_spec(spec)
    sys.modules[spec.name] = controller
    spec.loader.exec_module(controller)
    return controller


def enable_dpi():
    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except AttributeError:
            pass


def dark_title_bar(window):
    if sys.platform != "win32":
        return
    try:
        window.update_idletasks()
        handle = ctypes.windll.user32.GetParent(window.winfo_id())
        dark = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(handle, 20, ctypes.byref(dark), ctypes.sizeof(dark))
    except AttributeError:
        pass


class RadioPanel:
    def __init__(self, window, project, controller):
        self.window = window
        self.project = project
        self.assets = project / "assets"
        self.controller = controller
        self.messages = SimpleQueue()
        self.action = None
        self.polling = False
        self.generation = 0
        self.state = "checking"
        self.previous_state = None
        self.error_detail = ""
        self.status_text = tk.StringVar(window)
        self.detail_text = tk.StringVar(window)
        self.images = []
        self.accounts_panel = None
        self.stations_panel = None

        dpi_scale = window.winfo_fpixels("1i") / 96
        self.scale = min(max(dpi_scale, 0.8), window.winfo_screenwidth() / (WIDTH + 24),
                         window.winfo_screenheight() / (HEIGHT + 72))
        width, height = self.px(WIDTH), self.px(HEIGHT)
        left = (window.winfo_screenwidth() - width) // 2
        top = (window.winfo_screenheight() - height) // 2
        window.title("Radio VI")
        window.protocol("WM_DELETE_WINDOW", self.close)
        window.geometry(f"{width}x{height}+{left}+{top}")
        window.resizable(False, False)
        window.configure(bg=PILL)

        family = self.family = next(
            (name for name in font.families(window) if name.casefold() == "gtaartdeco condensed"), "Arial Narrow"
        )
        self.button_type = (family, -self.px(23), "bold")
        self.canvas = tk.Canvas(window, width=width, height=height, bd=0, highlightthickness=0, bg=PILL)
        self.canvas.pack(fill="both", expand=True)
        self.draw_background(width, height)
        self.logo = self.brand_image("radio-vi-logo-neon.png", "radio-vi-logo.png")
        self.draw_logo(family)
        icon = self.brand_image("favicon.ico")
        if icon:
            window.iconphoto(True, *[
                self.photo(ImageOps.pad(icon, (size, size), Image.Resampling.LANCZOS)) for size in (32, 48, 64)
            ])

        self.indicator = self.canvas.create_oval(*self.coords(179, 154, 189, 164), outline="")
        state = tk.Label(window, textvariable=self.status_text, font=(family, -self.px(26), "bold"),
                         fg=TEXT, bg=PILL, bd=0, highlightthickness=0)
        self.canvas.create_window(*self.coords(276, 159), window=state, width=self.px(154), height=self.px(34))
        self.detail = self.canvas.create_text(*self.coords(268, 219), justify="center", width=self.px(455),
                                              font=(family, -self.px(17)), fill=SUBTITLE)

        self.start_button = self.add_button("Encender", "controller-cross.png", 115, self.start_radio)
        self.stop_button = self.add_button("Apagar", "controller-circle.png", 268, self.stop_radio)
        self.accounts_button = self.add_button("Usuarios", "controller-square.png", 421, self.open_accounts)
        self.stations_button = self.add_button("Gestionar emisoras", "controller-select.png", 268,
                                               self.open_stations, y=362, width=447)
        self.style_button(self.accounts_button, True, primary=False)
        self.style_button(self.stations_button, True, primary=False)
        dark_title_bar(window)
        self.show_state("checking", "Comprobando el servidor y el túnel…")
        self.poll_status()
        window.after(50, self.read_messages)

    def px(self, value):
        return max(1, round(value * self.scale))

    def coords(self, *values):
        return tuple(round(value * self.scale) for value in values)

    def photo(self, image):
        picture = ImageTk.PhotoImage(image, master=self.window)
        self.images.append(picture)
        return picture

    def draw_background(self, width, height):
        try:
            with Image.open(self.assets / "city.webp") as source:
                city = ImageOps.fit(source.convert("RGB"), (width, height), Image.Resampling.LANCZOS)
            city = city.filter(ImageFilter.GaussianBlur(self.px(19)))
            city = ImageEnhance.Color(city).enhance(0.82)
        except OSError:
            city = Image.new("RGB", (width, height), "#584052")
        photo = Image.blend(city, Image.new("RGB", (width, height), "#261a2c"), 0.57).convert("RGBA")
        shade = Image.new("RGBA", photo.size)
        draw = ImageDraw.Draw(shade)
        for y in range(height):
            alpha = round(25 + 140 * (y / height) ** 2)
            draw.line((0, y, width, y), fill=(15, 11, 20, alpha))
        photo.alpha_composite(shade)
        draw = ImageDraw.Draw(photo)
        draw.rounded_rectangle(self.coords(163, 138, 373, 181), radius=self.px(7),
                               fill=PILL, outline="#635065", width=self.px(1))
        draw.line(self.coords(48, 258, 488, 258), fill="#655269", width=self.px(1))
        self.canvas.create_image(0, 0, image=self.photo(photo), anchor="nw")

    def brand_image(self, *filenames):
        bundle = Path(getattr(sys, "_MEIPASS", self.assets.parent)) / "assets"
        for folder in dict.fromkeys((self.assets, bundle)):
            for name in filenames:
                try:
                    with Image.open(folder / name) as source:
                        image = source.convert("RGBA")
                    if image.getbbox():
                        return image.crop(image.getbbox())
                except OSError:
                    continue
        return None

    def draw_logo(self, family):
        if self.logo:
            logo = self.logo.copy()
            logo.thumbnail((self.px(275), self.px(102)), Image.Resampling.LANCZOS)
            self.canvas.create_image(*self.coords(268, 75), image=self.photo(logo))
        else:
            self.canvas.create_text(*self.coords(268, 75), text="Radio VI", fill="#ffd2e6",
                                    font=(family, -self.px(59), "bold"))

    def add_button(self, label, icon_file, x, command, *, y=297, width=141):
        icon = None
        try:
            with Image.open(self.assets / icon_file) as source:
                original = source.convert("RGBA")
                icon = self.photo(ImageOps.contain(original, (self.px(25), self.px(25)), Image.Resampling.LANCZOS))
        except OSError:
            pass
        button = tk.Button(self.window, text=label, image=icon or "", compound="left", command=command,
                           font=self.button_type, bd=0, highlightthickness=self.px(1), highlightcolor=FOCUS,
                           relief="flat", overrelief="flat", takefocus=True, padx=self.px(10), pady=0)
        button.controller_icon = icon or ""
        self.canvas.create_window(*self.coords(x, y), window=button, width=self.px(width), height=self.px(52))

        def activate(_):
            button.invoke()
            return "break"

        button.bind("<Return>", activate)
        return button

    def show_state(self, state, detail):
        self.state = state if state in STATUS_STYLE else "error"
        title, color = STATUS_STYLE[self.state]
        self.status_text.set(title.upper())
        self.detail_text.set(detail)
        self.canvas.itemconfigure(self.indicator, fill=color)
        self.canvas.itemconfigure(self.detail, text=detail)
        start = self.state in {"offline", "local", "error"}
        stop = self.state in {"online", "local", "error"}
        self.style_button(self.start_button, start, primary=True)
        self.style_button(self.stop_button, stop, primary=False)

    @staticmethod
    def style_button(button, enabled, *, primary):
        foreground = "#241822" if primary else TEXT
        background = "#f6e8ed" if enabled and primary else "#382735" if enabled else "#261f2b"
        hover = "#ffd4e5" if primary else "#63364e"
        border = "#fdf2f5" if enabled and primary else "#98748a" if enabled else "#443647"
        button.configure(state="normal" if enabled else "disabled", cursor="hand2" if enabled else "arrow",
                         image=button.controller_icon if enabled else "",
                         fg=foreground, bg=background, activeforeground=foreground, activebackground=hover,
                         disabledforeground="#8b7b8c", highlightbackground=border)

    def read_status(self):
        try:
            return self.controller.get_status()
        except Exception as error:
            return "error", str(error)

    def poll_status(self):
        if not self.action and not self.polling:
            self.polling = True
            generation = self.generation

            def measure():
                self.messages.put(("status", generation, self.read_status()))

            Thread(target=measure, daemon=True).start()
        self.window.after(STATUS_INTERVAL_MS, self.poll_status)

    def start_radio(self):
        self.change_service("starting", "Iniciando el servidor y el túnel…", self.controller.launch)

    def stop_radio(self):
        self.change_service("stopping", "Deteniendo el servidor y el túnel…", self.controller.shutdown)

    def open_accounts(self):
        if self.accounts_panel is not None and self.accounts_panel.window.winfo_exists():
            self.accounts_panel.window.lift()
            return
        try:
            accounts = AccountStore()
            users = accounts.list_users()
        except ACCOUNT_ERRORS as error:
            messagebox.showerror("Usuarios de Radio VI", str(error), parent=self.window)
            return
        self.accounts_panel = AccountsPanel(self, accounts, users)

    def open_stations(self):
        if self.stations_panel is not None and self.stations_panel.window.winfo_exists():
            self.stations_panel.window.lift()
            return
        try:
            manager = ManagedStations(self.project)
            self.stations_panel = StationsPanel(self, manager)
        except (ValueError, OSError, sqlite3.Error) as error:
            messagebox.showerror("Gestionar emisoras", str(error), parent=self.window)

    def close(self):
        if self.stations_panel is not None and not self.stations_panel.close():
            return
        self.window.destroy()

    def change_service(self, state, detail, operation):
        if self.action:
            return
        self.action = state
        self.error_detail = ""
        self.generation += 1
        generation = self.generation
        self.show_state(state, detail)

        def run():
            failure = ""
            try:
                if state == "starting":
                    operation(progress=lambda line: self.messages.put(("progress", generation, line)))
                else:
                    operation()
            except Exception as error:
                failure = str(error)
            self.messages.put(("complete", generation, (self.read_status(), failure)))

        Thread(target=run).start()

    def read_messages(self):
        try:
            while True:
                kind, generation, result = self.messages.get_nowait()
                if kind == "status":
                    self.polling = False
                if generation != self.generation:
                    continue
                if kind == "progress":
                    self.show_state(self.action, result)
                elif kind == "complete":
                    self.action = None
                    (state, detail), self.error_detail = result
                    self.previous_state = state
                    self.show_state(state, self.error_detail or detail)
                elif not self.action:
                    state, detail = result
                    if state != self.previous_state:
                        self.error_detail = ""
                    self.previous_state = state
                    self.show_state(state, self.error_detail or detail)
        except Empty:
            pass
        self.window.after(50, self.read_messages)


def pin_input(value):
    return not value or len(value) <= 4 and value.isascii() and value.isdecimal()


class ResetPinDialog(simpledialog.Dialog):
    def __init__(self, parent, username):
        self.username = username
        super().__init__(parent, "Cambiar PIN")

    def body(self, master):
        tk.Label(master, text=f"PIN nuevo de 4 dígitos para {self.username}").pack(pady=(0, 5))
        self.pin = tk.Entry(master, show="•", validate="key", validatecommand=(
            self.register(pin_input), "%P"
        ))
        self.pin.pack(fill="x")
        return self.pin

    def validate(self):
        return valid_pin(self.pin.get())

    def apply(self):
        self.result = self.pin.get()


def recovery_recipient(value):
    if not value.isascii() or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("Introduce una dirección de correo válida.")
    value = value.strip()
    try:
        address = Address(addr_spec=value)
    except (ValueError, HeaderParseError, IndexError) as error:
        raise ValueError("Introduce una dirección de correo válida.") from error
    if not address.username or not address.domain or address.addr_spec != value:
        raise ValueError("Introduce una dirección de correo válida.")
    return address.addr_spec


class RecoveryEmailDialog(simpledialog.Dialog):
    def __init__(self, parent, username):
        self.username = username
        self.address = None
        super().__init__(parent, "Recuperar PIN por correo")

    def body(self, master):
        tk.Label(master, text=f"Correo indicado por {self.username}").pack(anchor="w", pady=(0, 5))
        self.email = tk.Entry(master, width=38)
        self.email.pack(fill="x")
        tk.Label(master, text="El enlace es de un solo uso y caduca en una hora.").pack(anchor="w", pady=(5, 0))
        return self.email

    def buttonbox(self):
        buttons = tk.Frame(self)
        tk.Button(buttons, text="Cancelar", command=self.cancel).pack(side="left", padx=5, pady=5)
        tk.Button(buttons, text="Preparar borrador", command=self.ok, default="active").pack(side="right", padx=5, pady=5)
        self.bind("<Return>", self.ok)
        self.bind("<Escape>", self.cancel)
        buttons.pack()

    def validate(self):
        try:
            self.address = recovery_recipient(self.email.get())
        except ValueError as error:
            messagebox.showwarning("Correo de recuperación", str(error), parent=self)
            return False
        return True

    def apply(self):
        self.result = self.address


class AccountsPanel:
    def __init__(self, radio, accounts, users):
        self.radio = radio
        self.accounts = accounts
        self.window = tk.Toplevel(radio.window, bg=PILL)
        self.window.withdraw()
        self.window.title("Usuarios de Radio VI")
        self.window.transient(radio.window)
        self.window.resizable(False, False)
        self.window.bind("<Escape>", lambda _: self.close())
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.username = tk.StringVar(self.window)
        self.pin = tk.StringVar(self.window)
        self.search = tk.StringVar(self.window)
        self.account_detail = tk.StringVar(self.window)
        self.feedback = tk.StringVar(self.window)
        self.users = []
        self.body_type = (radio.family, -radio.px(17))
        self.label_type = (radio.family, -radio.px(18), "bold")

        panel = tk.Frame(self.window, bg=PILL, padx=radio.px(28), pady=radio.px(21))
        panel.pack(fill="both", expand=True)
        panel.grid_columnconfigure(1, weight=1)
        panel.grid_rowconfigure(3, weight=1)
        header = tk.Frame(panel, bg=PILL)
        header.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.label(header, "USUARIOS", font=(radio.family, -radio.px(30), "bold")).pack(side="left")
        if self.radio.logo:
            logo = self.radio.logo.copy()
            logo.thumbnail((radio.px(98), radio.px(38)), Image.Resampling.LANCZOS)
            self.header_logo = ImageTk.PhotoImage(logo, master=self.window)
            tk.Label(header, bg=PILL, image=self.header_logo, bd=0).pack(side="right")
        self.label(panel, "Gestiona las cuentas y sus PIN de acceso.", fg=SUBTITLE).grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(0, radio.px(17))
        )

        self.label(panel, "Buscar cuenta").grid(row=2, column=0, sticky="w", padx=(0, radio.px(18)))
        search_input = self.entry(panel, self.search)
        search_input.grid(row=2, column=1, sticky="ew", ipady=radio.px(3))
        list_panel = tk.Frame(panel, bg=FIELD_BORDER, padx=1, pady=1)
        list_panel.grid(row=3, column=0, columnspan=2, sticky="nsew", pady=(radio.px(5), 0))
        self.user_list = tk.Listbox(list_panel, height=4, exportselection=False, font=self.body_type,
                                    fg=TEXT, bg=FIELD, bd=0, highlightthickness=1,
                                    highlightbackground=FIELD, highlightcolor=FOCUS,
                                    selectforeground="#241822", selectbackground="#ffd4e5",
                                    activestyle="none")
        self.user_list.pack(side="left", fill="both", expand=True)
        scroll = tk.Scrollbar(list_panel, orient="vertical", command=self.user_list.yview)
        scroll.pack(side="right", fill="y")
        self.user_list.configure(yscrollcommand=scroll.set)

        account_actions = tk.Frame(panel, bg=PILL)
        account_actions.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(radio.px(5), radio.px(16)))
        self.label(account_actions, textvariable=self.account_detail, fg=SUBTITLE).pack(anchor="w", pady=(0, radio.px(7)))
        self.reset_button = self.button(account_actions, "Cambiar PIN", self.reset_pin)
        self.reset_button.pack(side="left", padx=(0, radio.px(7)))
        self.recover_button = self.button(account_actions, "Recuperar por correo", self.recover_pin)
        self.recover_button.pack(side="left", padx=(0, radio.px(7)))
        self.delete_button = self.button(account_actions, "Eliminar", self.delete_user)
        self.delete_button.pack(side="right")
        self.user_list.bind("<<ListboxSelect>>", self.update_account_actions)
        self.search.trace_add("write", self.filter_users)

        self.label(panel, "CUENTA NUEVA", font=self.label_type).grid(row=5, column=0, columnspan=2, sticky="w")
        self.label(panel, "Usuario").grid(row=6, column=0, sticky="w", padx=(0, radio.px(18)))
        username = self.entry(panel, self.username)
        username.grid(row=6, column=1, sticky="ew", pady=(radio.px(5), radio.px(7)), ipady=radio.px(3))
        self.label(panel, "PIN").grid(row=7, column=0, sticky="w")
        pin = self.entry(panel, self.pin, show="•", validate="key", validatecommand=(
            self.window.register(pin_input), "%P"
        ))
        pin.grid(row=7, column=1, sticky="ew", ipady=radio.px(3))
        pin.bind("<Return>", lambda _: self.create_user())
        self.label(panel, "4 dígitos.", fg=SUBTITLE).grid(
            row=8, column=1, sticky="w", pady=(radio.px(3), 0)
        )
        self.feedback_label = self.label(panel, textvariable=self.feedback, wraplength=radio.px(416),
                                         justify="left", height=2, anchor="nw")
        self.feedback_label.grid(row=9, column=0, columnspan=2, sticky="w", pady=(radio.px(6), radio.px(9)))

        footer = tk.Frame(panel, bg=PILL)
        footer.grid(row=10, column=0, columnspan=2, sticky="ew")
        self.button(footer, "Cerrar", self.close).pack(side="left")
        self.button(footer, "Crear usuario", self.create_user, primary=True).pack(side="right")

        self.show_users(users)
        self.window.update_idletasks()
        width = min(max(radio.px(475), self.window.winfo_reqwidth()), self.window.winfo_screenwidth())
        height = min(self.window.winfo_reqheight(), self.window.winfo_screenheight() - radio.px(48))
        left = radio.window.winfo_rootx() + (radio.window.winfo_width() - width) // 2
        top = radio.window.winfo_rooty() + (radio.window.winfo_height() - height) // 2
        left = max(0, min(left, self.window.winfo_screenwidth() - width))
        top = max(0, min(top, self.window.winfo_screenheight() - height - radio.px(40)))
        self.window.geometry(f"{width}x{height}+{left}+{top}")
        self.window.deiconify()
        dark_title_bar(self.window)
        self.window.grab_set()
        (search_input if users else username).focus_set()

    def label(self, parent, text="", **options):
        options = {"font": self.body_type, "fg": TEXT, **options}
        return tk.Label(parent, text=text, bg=PILL, bd=0, **options)

    def entry(self, parent, variable, **options):
        return tk.Entry(parent, textvariable=variable, font=self.body_type, bg=FIELD, fg=TEXT,
                        insertbackground=TEXT, bd=0, highlightthickness=1,
                        highlightbackground=FIELD_BORDER, highlightcolor=FOCUS, **options)

    def button(self, parent, label, command, *, primary=False):
        button = tk.Button(parent, text=label, command=command, font=self.label_type, bd=0,
                           highlightthickness=1, highlightcolor=FOCUS, relief="flat",
                           padx=self.radio.px(11), pady=self.radio.px(5), takefocus=True)
        button.controller_icon = ""
        self.radio.style_button(button, True, primary=primary)

        def activate(_):
            button.invoke()
            return "break"

        button.bind("<Return>", activate)
        return button

    def selected_user(self):
        selection = self.user_list.curselection()
        return self.user_list.get(selection[0]) if selection else None

    def update_account_actions(self, _=None):
        selected = self.selected_user()
        for button in (self.reset_button, self.recover_button, self.delete_button):
            self.radio.style_button(button, selected is not None, primary=False)
        if selected is None:
            self.account_detail.set("Selecciona una cuenta." if self.user_list.size() else "No hay cuentas en esta búsqueda.")
            return
        try:
            length = self.accounts.pin_length(username_key(selected)[1], default=None)
        except ACCOUNT_ERRORS:
            self.account_detail.set("No se pudo consultar el formato del PIN.")
            return
        if length == 4:
            self.account_detail.set("PIN de 4 cifras")
        elif length:
            self.account_detail.set(f"PIN anterior de {length} cifras · Cambio pendiente")
        else:
            self.account_detail.set("Formato del PIN por confirmar")

    def show_users(self, users, selected=None):
        self.users = users
        self.filter_users(selected=selected)

    def filter_users(self, *_, selected=None):
        selected = selected or self.selected_user()
        query = self.search.get().strip().casefold()
        users = [user for user in self.users if query in user.casefold()]
        self.user_list.delete(0, "end")
        if users:
            self.user_list.insert("end", *users)
        if selected in users:
            index = users.index(selected)
            self.user_list.selection_set(index)
            self.user_list.see(index)
        self.update_account_actions()

    def show_feedback(self, message, *, error=False):
        self.feedback_label.configure(fg="#ffa9b4" if error else "#a7edc1")
        self.feedback.set(message)

    def create_user(self):
        username = self.username.get().strip()
        pin = self.pin.get()
        if not valid_pin(pin):
            self.show_feedback("El PIN debe tener 4 dígitos.", error=True)
            return
        try:
            self.accounts.create_user(username, pin)
            username, _ = username_key(username)
            self.search.set("")
            self.show_users(self.accounts.list_users(), username)
        except ACCOUNT_ERRORS as error:
            self.show_feedback(str(error), error=True)
            return
        self.username.set("")
        self.pin.set("")
        self.show_feedback(f"Cuenta creada para {username}.")

    def reset_pin(self):
        username = self.selected_user()
        if username is None:
            return
        pin = ResetPinDialog(self.window, username).result
        self.window.grab_set()
        if pin is None:
            return
        try:
            self.accounts.set_pin(username, pin)
        except ACCOUNT_ERRORS as error:
            self.show_feedback(str(error), error=True)
            return
        self.update_account_actions()
        self.show_feedback(f"PIN actualizado para {username}.")

    def recover_pin(self):
        username = self.selected_user()
        if username is None:
            return
        recipient = RecoveryEmailDialog(self.window, username).result
        self.window.grab_set()
        if not recipient:
            return
        try:
            link = self.accounts.create_recovery_link(username)
        except ACCOUNT_ERRORS as error:
            self.show_feedback(str(error), error=True)
            return
        message = (f"Hola, {username}:\n\n"
                   f"Usa este enlace para elegir tu nuevo PIN de Radio VI:\n{link}\n\n"
                   "El enlace es de un solo uso y caduca en una hora. "
                   "Si no solicitaste recuperar tu PIN, puedes ignorar este mensaje.")
        email = urlencode({"subject": "Recupera tu acceso a Radio VI", "body": message}, quote_via=quote)
        try:
            opened = webbrowser.open(f"mailto:{quote(recipient, safe='@')}?{email}")
        except (OSError, webbrowser.Error):
            opened = False
        if opened:
            self.show_feedback("Borrador preparado. Revísalo y envíalo desde tu aplicación de correo.")
        elif messagebox.askyesno("Correo de recuperación", "No se pudo abrir la aplicación de correo. "
                                 "¿Copiar el enlace para enviarlo manualmente?", parent=self.window):
            self.window.clipboard_clear()
            self.window.clipboard_append(link)
            self.show_feedback("Enlace copiado. Compártelo con la persona que solicitó el cambio.")
        else:
            self.show_feedback("No se pudo abrir la aplicación de correo.", error=True)

    def delete_user(self):
        username = self.selected_user()
        if username is None or not messagebox.askyesno(
            "Eliminar cuenta", f"¿Quieres quitar el acceso de {username}?", parent=self.window
        ):
            return
        try:
            self.accounts.delete_user(username)
            self.show_users(self.accounts.list_users())
        except ACCOUNT_ERRORS as error:
            self.show_feedback(str(error), error=True)
            return
        self.show_feedback(f"Acceso retirado a {username}.")

    def close(self):
        self.pin.set("")
        self.window.destroy()
        self.radio.accounts_panel = None
        self.radio.accounts_button.focus_set()


def main():
    parser = argparse.ArgumentParser(description="Panel de escritorio de Radio VI")
    parser.add_argument("--project", type=Path)
    args = parser.parse_args()
    enable_dpi()
    window = tk.Tk()
    window.withdraw()
    try:
        project = find_project(args.project)
        controller = load_controller(project)
        RadioPanel(window, project, controller)
    except (OSError, ImportError) as error:
        messagebox.showerror("Radio VI", str(error), parent=window)
        window.destroy()
        return
    window.deiconify()
    window.mainloop()


if __name__ == "__main__":
    main()
