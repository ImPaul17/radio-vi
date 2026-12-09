"""Launcher window for importing and publishing radio stations."""

from collections import defaultdict, deque
from pathlib import Path
from queue import Empty, SimpleQueue
import sqlite3
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from urllib.parse import urlsplit

from PIL import Image, ImageOps, ImageTk

from spotify_catalog import is_spotify_source
from station_import import discard_tracks, import_tracks, retry_spotify_audio


BACKGROUND = "#211925"
FIELD = "#302438"
BORDER = "#6e536b"
FOCUS = "#ff9fc9"
TEXT = "#fff8f8"
SOFT = "#efe1e9"
SECTIONS = {"Radio": "radio", "Extra Radio": "extra", "Bajo Demanda": "demand"}
SECTION_TITLES = {key: title for title, key in SECTIONS.items()}
AUDIO_TYPES = (("Archivos de audio", "*.m4a *.mp3 *.flac *.wav *.ogg *.opus *.aac *.wma *.aiff"), ("Todos los archivos", "*.*"))
IMPORT_TYPES = (AUDIO_TYPES[0], ("Listas CSV de Spotify", "*.csv"), AUDIO_TYPES[1])


def spotify_source(link):
    if not is_spotify_source(link):
        return None
    try:
        url = urlsplit(link)
    except ValueError:
        return None
    if url.scheme == "spotify":
        parts = url.path.split(":")
    elif url.hostname in {"open.spotify.com", "play.spotify.com"}:
        parts = url.path.strip("/").split("/")
        if parts and parts[0].startswith("intl-"):
            parts = parts[1:]
        if parts and parts[0] == "embed":
            parts = parts[1:]
        if len(parts) == 4 and parts[0] == "user" and parts[2] == "playlist":
            parts = parts[2:]
    else:
        return f"{url.hostname}{url.path.rstrip('/')}"
    return "/".join(parts) if len(parts) == 2 and parts[0] in {"track", "playlist", "album"} else None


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
        self.name = tk.StringVar(self.window)
        self.section = tk.StringVar(self.window, value="Extra Radio")
        self.link = tk.StringVar(self.window)
        self.download_youtube = tk.BooleanVar(self.window, value=True)
        self.status = tk.StringVar(self.window)
        self.track_summary = tk.StringVar(self.window)
        self.track_detail = tk.StringVar(self.window)
        self.published_summary = tk.StringVar(self.window)
        self.tracks = []
        self.cover_path = None
        self.messages = SimpleQueue()
        self.busy = False
        self.body_type = (radio.family, -self.px(17))
        self.button_type = (radio.family, -self.px(18), "bold")
        self.editor_controls = []
        self.build()
        self.show_tab("published")
        self.refresh_tracks()
        self.update_actions()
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
        self.window.minsize(min(width, self.px(610)), min(height, self.px(485)))

    def label(self, parent, text="", **options):
        return tk.Label(parent, text=text, bg=BACKGROUND, bd=0, **({"font": self.body_type, "fg": TEXT} | options))

    def frame(self, parent):
        return tk.Frame(parent, bg=BACKGROUND)

    def entry(self, parent, variable):
        control = tk.Entry(parent, textvariable=variable, font=self.body_type, bg=FIELD, fg=TEXT,
                           insertbackground=TEXT, disabledbackground=FIELD, disabledforeground=SOFT,
                           bd=0, highlightthickness=1, highlightbackground=BORDER, highlightcolor=FOCUS)
        self.editor_controls.append(control)
        return control

    def button(self, parent, title, action, *, primary=False):
        button = tk.Button(parent, text=title, command=action, font=self.button_type, bd=0, relief="flat",
                           highlightthickness=1, highlightcolor=FOCUS, padx=self.px(10), pady=self.px(4), takefocus=True)
        button.controller_icon = ""
        self.radio.style_button(button, True, primary=primary)

        def activate(_):
            button.invoke()
            return "break"

        button.bind("<Return>", activate)
        return button

    def build(self):
        pad = self.px
        outer = tk.Frame(self.window, bg=BACKGROUND, padx=pad(23), pady=pad(17))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(2, weight=1)

        header = self.frame(outer)
        header.grid(row=0, column=0, sticky="ew")
        self.label(header, "GESTIONAR EMISORAS", font=(self.radio.family, -pad(29), "bold")).pack(side="left")
        if self.radio.logo:
            logo = self.radio.logo.copy()
            logo.thumbnail((pad(117), pad(39)), Image.Resampling.LANCZOS)
            self.header_logo = ImageTk.PhotoImage(logo, master=self.window)
            self.label(header, image=self.header_logo).pack(side="right")

        modes = self.frame(outer)
        modes.grid(row=1, column=0, sticky="ew", pady=(pad(9), pad(12)))
        self.edit_tab = self.button(modes, "Nueva emisora", lambda: self.show_tab("edit"), primary=True)
        self.edit_tab.pack(side="left", padx=(0, pad(8)))
        self.published_tab = self.button(modes, "Publicadas", lambda: self.show_tab("published"))
        self.published_tab.pack(side="left")
        self.label(modes, textvariable=self.published_summary, fg=SOFT).pack(side="right")

        self.editor = self.frame(outer)
        self.editor.grid(row=2, column=0, sticky="nsew")
        self.editor.columnconfigure(1, weight=1)
        self.editor.rowconfigure(0, weight=1)

        cover = self.frame(self.editor)
        cover.grid(row=0, column=0, sticky="nw", padx=(0, pad(18)))
        image_size = pad(151)
        self.cover_preview = tk.Canvas(cover, width=image_size, height=image_size, bg=FIELD, bd=0,
                                      highlightthickness=1, highlightbackground=BORDER)
        self.cover_preview.pack()
        self.cover_hint = self.cover_preview.create_text(image_size // 2, image_size // 2, text="PORTADA\n1500 × 1500",
                                                         fill=SOFT, justify="center", font=self.button_type)
        self.cover_button = self.button(cover, "Elegir portada…", self.choose_cover)
        self.cover_button.pack(fill="x", pady=(pad(8), 0))

        form = self.frame(self.editor)
        form.grid(row=0, column=1, sticky="nsew")
        form.columnconfigure(0, weight=1)
        form.rowconfigure(6, weight=1)
        self.label(form, "Nombre de la emisora").grid(row=0, column=0, sticky="w")
        self.label(form, "Sección").grid(row=0, column=1, sticky="w", padx=(pad(9), 0))
        self.name_input = self.entry(form, self.name)
        self.name_input.grid(row=1, column=0, sticky="ew", ipady=pad(4))
        section_button = tk.OptionMenu(form, self.section, *SECTIONS)
        section_button.configure(bg=FIELD, fg=TEXT, font=self.body_type, bd=0, highlightthickness=1,
                                 highlightbackground=BORDER, activebackground=FIELD, activeforeground=TEXT)
        section_button["menu"].configure(bg=FIELD, fg=TEXT, font=self.body_type, activebackground=FOCUS,
                                         activeforeground=BACKGROUND, bd=0)
        section_button.grid(row=1, column=1, sticky="ew", padx=(pad(9), 0))
        self.editor_controls.append(section_button)

        self.label(form, "Canción, álbum o playlist de Spotify o YouTube").grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(pad(11), 0))
        self.link_input = self.entry(form, self.link)
        self.link_input.grid(row=3, column=0, sticky="ew", ipady=pad(4))
        self.link_input.bind("<Return>", self.import_link_with_key)
        self.link_button = self.button(form, "Importar enlace", self.import_link)
        self.link_button.grid(row=3, column=1, sticky="ew", padx=(pad(9), 0))

        import_options = self.frame(form)
        import_options.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(pad(6), pad(7)))
        download = tk.Checkbutton(import_options, text="Importar audio autorizado de YouTube", variable=self.download_youtube,
                                  font=self.body_type, bg=BACKGROUND, fg=SOFT, activebackground=BACKGROUND,
                                  activeforeground=TEXT, selectcolor=FIELD, highlightthickness=0, bd=0)
        download.pack(side="left")
        self.editor_controls.append(download)
        self.files_button = self.button(import_options, "Añadir archivos…", self.import_files)
        self.files_button.pack(side="right")

        track_bar = self.frame(form)
        track_bar.grid(row=5, column=0, columnspan=2, sticky="ew")
        track_bar.columnconfigure(0, weight=1)
        self.label(track_bar, textvariable=self.track_summary).grid(row=0, column=0, sticky="w")
        self.retry_button = self.button(track_bar, "Reintentar pendientes", self.retry_pending_spotify)
        self.retry_button.grid(row=0, column=1, sticky="e", padx=(pad(6), 0))
        self.track_list = self.table(form, ("title", "artist", "source"),
                                     ("Canción", "Artista", "Disponible"), (180, 110, 75), row=6, rows=6)
        self.track_list.bind("<<TreeviewSelect>>", lambda _: self.update_actions())
        controls = self.frame(form)
        controls.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(pad(7), 0))
        self.remove_button = self.button(controls, "Quitar", self.remove_tracks)
        self.up_button = self.button(controls, "↑", lambda: self.move_track(-1))
        self.down_button = self.button(controls, "↓", lambda: self.move_track(1))
        self.attach_button = self.button(controls, "Adjuntar audio…", self.attach_audio)
        for button in (self.remove_button, self.up_button, self.down_button):
            button.pack(side="left", padx=(0, pad(6)))
        self.attach_button.pack(side="right")
        self.detail_label = self.label(form, textvariable=self.track_detail, fg=SOFT, anchor="w", justify="left",
                                       wraplength=pad(390))
        self.detail_label.grid(row=8, column=0, columnspan=2, sticky="ew", pady=(pad(5), 0))

        self.published = self.frame(outer)
        self.published.columnconfigure(0, weight=1)
        self.published.rowconfigure(0, weight=1)
        self.published_list = self.table(self.published, ("count",), ("Pistas",), (90,), row=0, rows=9, tree=True)
        self.published_list.heading("#0", text="Emisora", anchor="w")
        self.published_list.column("#0", width=pad(415), minwidth=pad(200))
        self.published_list.tag_configure("section", background="#382735", foreground="#ffc9df", font=self.button_type)
        self.published_list.configure(selectmode="browse")

        footer = self.frame(outer)
        footer.grid(row=3, column=0, sticky="ew", pady=(pad(12), 0))
        footer.columnconfigure(0, weight=1)
        self.status_label = self.label(footer, textvariable=self.status, fg=SOFT, anchor="w", justify="left",
                                       wraplength=pad(540), height=2)
        self.status_label.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, pad(7)))
        self.button(footer, "Cerrar", self.close).grid(row=1, column=0, sticky="w")
        self.publish_button = self.button(footer, "Publicar emisora", self.publish, primary=True)
        self.publish_button.grid(row=1, column=1, sticky="e")
        self.name.trace_add("write", self.fields_changed)
        self.link.trace_add("write", self.fields_changed)

    def table(self, parent, columns, titles, widths, *, row, rows, tree=False):
        frame = tk.Frame(parent, bg=BORDER, padx=1, pady=1)
        frame.grid(row=row, column=0, columnspan=2, sticky="nsew", pady=(self.px(4), 0))
        style = ttk.Style(self.window)
        style.theme_use("clam")
        style.configure("RadioStations.Treeview", font=self.body_type, background=FIELD, fieldbackground=FIELD,
                        foreground=TEXT, borderwidth=0, rowheight=self.px(26))
        style.map("RadioStations.Treeview", background=[("selected", "#ffd4e5")], foreground=[("selected", BACKGROUND)])
        style.configure("RadioStations.Treeview.Heading", font=self.button_type, background="#382735", foreground=TEXT,
                        borderwidth=0, relief="flat", padding=self.px(3))
        style.map("RadioStations.Treeview.Heading", background=[("active", "#523749")])
        style.configure("RadioStations.Vertical.TScrollbar", background=BORDER, troughcolor=FIELD,
                        borderwidth=0, arrowcolor=TEXT, gripcount=0, arrowsize=self.px(12))
        table = ttk.Treeview(frame, columns=columns, show="tree headings" if tree else "headings", height=rows,
                             style="RadioStations.Treeview")
        for key, title, width in zip(columns, titles, widths):
            table.heading(key, text=title, anchor="w")
            table.column(key, minwidth=self.px(52), width=self.px(width), stretch=key == "title")
        scroll = ttk.Scrollbar(frame, orient="vertical", command=table.yview, style="RadioStations.Vertical.TScrollbar")
        table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        table.pack(side="left", fill="both", expand=True)
        return table

    def show_tab(self, name):
        editing = name == "edit"
        self.radio.style_button(self.edit_tab, True, primary=editing)
        self.radio.style_button(self.published_tab, True, primary=not editing)
        if editing:
            self.published.grid_remove()
            self.editor.grid()
            self.publish_button.grid()
            self.name_input.focus_set()
        else:
            self.show_published()
            self.editor.grid_remove()
            self.published.grid(row=2, column=0, sticky="nsew")
            self.publish_button.grid_remove()

    def show_published(self):
        try:
            stations = self.manager.list_published_stations()
        except (OSError, sqlite3.Error, ValueError):
            self.feedback("No se pudo consultar la lista de emisoras publicadas.", error=True)
            return
        self.published_list.delete(*self.published_list.get_children())
        for key, title in SECTION_TITLES.items():
            self.published_list.insert("", "end", iid=key, text=title, open=True, tags=("section",))
        for station in stations:
            self.published_list.insert(station["section"], "end", text=station["title"], values=(len(station["tracks"]),))
        count = len(stations)
        self.published_summary.set(f"{count} publicada" if count == 1 else f"{count} publicadas")

    def fields_changed(self, *_):
        self.update_actions()

    def feedback(self, message, *, error=False, success=False):
        self.status_label.configure(fg="#ffa9b4" if error else "#a7edc1" if success else SOFT)
        self.status.set(message)

    def choose_cover(self):
        selected = filedialog.askopenfilename(parent=self.window, title="Portada de 1500 × 1500 px",
                                               filetypes=(("Imágenes", "*.png *.jpg *.jpeg *.webp"),))
        if not selected:
            return
        try:
            with Image.open(selected) as image:
                if image.size != (1500, 1500):
                    raise ValueError(f"La portada mide {image.width} × {image.height} px. Elige una de 1500 × 1500 px.")
                size = self.px(151)
                preview = ImageOps.contain(image.convert("RGBA"), (size, size), Image.Resampling.LANCZOS)
            self.cover_image = ImageTk.PhotoImage(preview, master=self.window)
        except (ValueError, OSError, Image.DecompressionBombError) as error:
            self.feedback(str(error), error=True)
            return
        self.cover_path = Path(selected)
        self.cover_preview.delete("preview")
        self.cover_preview.create_image(1, 1, image=self.cover_image, anchor="nw", tags="preview")
        self.feedback("Portada lista. Se guardará el PNG original y una copia WebP de 384 × 384 px.")
        self.update_actions()

    def import_link_with_key(self, _):
        self.link_button.invoke()
        return "break"

    def import_link(self):
        source = self.link.get().strip()
        if source:
            self.start_import((source,), download_youtube=self.download_youtube.get(), clear_url=True,
                              spotify_key=spotify_source(source))

    def import_files(self):
        files = filedialog.askopenfilenames(parent=self.window, title="Añadir audio o una lista CSV", filetypes=IMPORT_TYPES)
        if files:
            single_csv = len(files) == 1 and Path(files[0]).suffix.casefold() == ".csv"
            self.start_import(files, spotify_key=f"csv:{Path(files[0]).resolve()}" if single_csv else None)

    def attach_audio(self):
        selected = self.selected_tracks()
        if len(selected) != 1:
            return
        path = filedialog.askopenfilename(parent=self.window, title="Adjuntar audio local", filetypes=AUDIO_TYPES)
        if path:
            self.start_import((path,), index=selected[0])

    def pending_spotify(self):
        return [track for track in self.tracks
                if track.get("externalUrl", "").startswith("https://open.spotify.com/track/") and not track.get("src")]

    @staticmethod
    def apply_audio(track, result):
        if result.get("src"):
            track.update({key: result[key] for key in ("src", "duration", "durationMs") if key in result})
            track.pop("importError", None)
        elif result.get("importError"):
            track["importError"] = result["importError"]

    def retry_pending_spotify(self):
        pending = self.pending_spotify()
        if not pending or self.busy:
            return
        selected = self.selected_tracks()
        available = {track["externalUrl"]: track for track in self.tracks if track.get("draft_import") and track.get("src")}
        # A duplicate in the draft can reuse a recording we already have.
        to_download = [track.copy() for track in pending if track["externalUrl"] not in available]

        def work():
            if not to_download:
                return []
            return retry_spotify_audio(self.radio.project, to_download,
                                       progress=lambda line: self.messages.put(("progress", str(line))))

        def complete(results):
            available.update({track["externalUrl"]: track for track in results})
            for track in pending:
                result = available.get(track["externalUrl"])
                if result:
                    self.apply_audio(track, result)
            self.refresh_tracks(selected)
            found = sum(bool(track.get("src")) for track in pending)
            remaining = len(pending) - found
            message = f"Audio añadido a {found} de {len(pending)} pistas pendientes."
            if remaining:
                message += " Selecciona una pista sin audio para ver el motivo."
            self.feedback(message, success=not remaining)

        self.run_task("Reintentando pistas pendientes de Spotify…", work, complete)

    def merge_spotify_tracks(self, tracks, spotify_key):
        existing = defaultdict(deque)
        for track in self.tracks:
            if track.get("draft_import") == spotify_key:
                existing[track.get("externalUrl")].append(track)
        added = attached = 0
        unused = []
        for track in tracks:
            link = track.get("externalUrl")
            previous = existing[link].popleft() if existing[link] else None
            if previous is None:
                self.tracks.append(track | {"draft_import": spotify_key})
                added += 1
            elif not previous.get("src"):
                self.apply_audio(previous, track)
                attached += bool(track.get("src"))
            elif track.get("src") != previous.get("src"):
                unused.append(track)
        self.discard(unused)
        return added, attached

    def start_import(self, sources, *, download_youtube=False, clear_url=False, index=None, spotify_key=None):
        existing_audio = tuple(track.copy() for track in self.tracks if track.get("draft_import") and track.get("src"))

        def work():
            tracks = []
            errors = []
            for source in sources:
                try:
                    tracks.extend(import_tracks(self.radio.project, source, download_youtube=download_youtube,
                                                 progress=lambda line: self.messages.put(("progress", str(line))),
                                                 existing_audio=existing_audio if spotify_key else ()))
                except (ValueError, OSError, RuntimeError) as error:
                    errors.append(str(error))
            return tracks, errors

        def complete(result):
            tracks, errors = result
            if index is None:
                if spotify_key and tracks:
                    added, attached = self.merge_spotify_tracks(tracks, spotify_key)
                else:
                    self.tracks.extend(tracks)
                if clear_url and tracks:
                    self.link.set("")
            elif tracks:
                track = tracks[0]
                if not track.get("src"):
                    self.feedback("No se pudo obtener audio del archivo seleccionado.", error=True)
                    return
                original = self.tracks[index]
                self.tracks[index] = original.copy()
                self.apply_audio(self.tracks[index], track)
                self.discard([original, *tracks[1:]])
            self.refresh_tracks((index,) if index is not None else ())
            if errors:
                prefix = f"Se añadieron {len(tracks)} pistas. " if tracks else ""
                self.feedback(f"{prefix}{errors[0]}", error=True)
            elif index is not None and tracks:
                self.feedback("Audio adjuntado a la canción.", success=True)
            elif spotify_key and tracks:
                batch = [track for track in self.tracks if track.get("draft_import") == spotify_key]
                local = sum(bool(track.get("src")) for track in batch)
                pending = len(batch) - local
                message = f"Spotify: {local} de {len(batch)} pistas con audio."
                if attached:
                    message += f" Audio añadido a {attached} pistas del borrador."
                if pending:
                    message += f" {pending} sin audio. Usa Reintentar pendientes o selecciona una pista para ver el motivo."
                elif not added and not attached:
                    message += " La lista ya está en el borrador."
                self.feedback(message, success=not pending)
            else:
                self.feedback(f"Pistas añadidas {len(tracks)}." if tracks else "El enlace no contiene pistas disponibles.",
                              error=not tracks, success=bool(tracks))

        self.run_task("Buscando audio para las pistas de Spotify…" if spotify_key else "Importando pistas…", work, complete)

    def run_task(self, status, work, on_complete):
        if self.busy:
            return
        self.busy = True
        self.feedback(status)
        self.update_actions()

        def worker():
            try:
                result = work()
            except Exception as error:
                self.messages.put(("error", str(error)))
            else:
                self.messages.put(("complete", result))

        Thread(target=worker, daemon=False).start()
        self.window.after(50, self.read_task_messages, on_complete)

    def read_task_messages(self, on_complete):
        try:
            while True:
                kind, payload = self.messages.get_nowait()
                if kind == "progress":
                    self.feedback(payload)
                    continue
                self.busy = False
                if kind == "error":
                    self.feedback(payload, error=True)
                else:
                    on_complete(payload)
                self.update_actions()
                return
        except Empty:
            self.window.after(50, self.read_task_messages, on_complete)

    def selected_tracks(self):
        return [int(index) for index in self.track_list.selection()]

    def refresh_tracks(self, selected=()):
        self.track_list.delete(*self.track_list.get_children())
        for index, track in enumerate(self.tracks):
            availability = "Audio local" if track.get("src") else "Sin audio" if track.get("importError") else "Enlace"
            self.track_list.insert("", "end", iid=str(index), values=(track["title"], track.get("artist", ""), availability))
        if selected:
            ids = [str(index) for index in selected]
            self.track_list.selection_set(*ids)
            self.track_list.see(ids[0])
        local = sum(bool(track.get("src")) for track in self.tracks)
        self.track_summary.set(f"{len(self.tracks)} pistas · {local} con audio · {len(self.tracks) - local} sin audio")
        self.update_actions()

    def update_actions(self):
        enabled = not self.busy
        selected = self.selected_tracks()
        index = selected[0] if len(selected) == 1 else None
        detail = self.tracks[index].get("importError", "") if index is not None and index < len(self.tracks) else ""
        self.track_detail.set(detail)
        if detail:
            self.detail_label.grid()
        else:
            self.detail_label.grid_remove()
        if self.pending_spotify():
            self.retry_button.grid()
            self.radio.style_button(self.retry_button, enabled, primary=False)
        else:
            self.retry_button.grid_remove()
        link = self.link.get().strip()
        self.link_button.configure(text="Importar con audio" if spotify_source(link) else "Importar enlace")
        for control in self.editor_controls:
            control.configure(state="normal" if enabled else "disabled")
        for button, active in ((self.link_button, bool(link)), (self.files_button, True),
                               (self.cover_button, True), (self.remove_button, bool(selected)),
                               (self.up_button, index is not None and index > 0),
                               (self.down_button, index is not None and index < len(self.tracks) - 1),
                               (self.attach_button, index is not None)):
            self.radio.style_button(button, enabled and active, primary=False)
        ready = bool(self.cover_path and self.name.get().strip() and self.tracks)
        self.radio.style_button(self.publish_button, enabled and ready, primary=True)

    def discard(self, tracks):
        referenced = {track.get("src") for track in self.tracks}
        unused = [track for track in tracks if track.get("src") and track["src"] not in referenced]
        try:
            discard_tracks(self.radio.project, unused)
        except OSError:
            # A local file may still be open. It stays private while the draft is unpublished.
            pass

    def remove_tracks(self):
        selected = set(self.selected_tracks())
        removed = [track for index, track in enumerate(self.tracks) if index in selected]
        self.tracks = [track for index, track in enumerate(self.tracks) if index not in selected]
        self.discard(removed)
        self.refresh_tracks()

    def move_track(self, direction):
        selected = self.selected_tracks()
        if len(selected) != 1:
            return
        index = selected[0]
        next_index = index + direction
        if 0 <= next_index < len(self.tracks):
            self.tracks[index], self.tracks[next_index] = self.tracks[next_index], self.tracks[index]
            self.refresh_tracks((next_index,))

    def publish(self):
        name, section = self.name.get().strip(), self.section.get()
        cover = self.cover_path
        tracks = [{key: value for key, value in track.items() if key not in {"draft_import", "importError"}}
                  for track in self.tracks]
        links = sum(not track.get("src") for track in tracks)
        retry = "Puedes usar Reintentar pendientes o adjuntar sus archivos de audio. " if self.pending_spotify() else (
            "Puedes adjuntar sus archivos de audio antes de publicar. "
        )
        if links and not messagebox.askyesno("Publicar emisora", f"{links} pistas se abrirán en su plataforma. "
                                             f"{retry}¿Continuar?",
                                             parent=self.window):
            return

        def complete(station):
            self.tracks.clear()
            self.cover_path = None
            self.cover_preview.delete("preview")
            self.name.set("")
            self.refresh_tracks()
            self.show_tab("published")
            self.feedback(f"{station['title']} publicada en {section}.", success=True)

        self.run_task("Guardando portada y publicando…", lambda: self.manager.publish(name, SECTIONS[section], cover, tracks), complete)

    def close(self):
        if self.busy:
            messagebox.showinfo("Gestionar emisoras", "Espera a que termine el trabajo en curso.", parent=self.window)
            return False
        if (self.name.get().strip() or self.cover_path or self.tracks) and not messagebox.askyesno(
                "Cerrar gestor", "¿Descartar el borrador de la emisora?", parent=self.window):
            return False
        discarded = self.tracks
        self.tracks = []
        self.discard(discarded)
        self.radio.stations_panel = None
        self.window.destroy()
        self.radio.stations_button.focus_set()
        return True
