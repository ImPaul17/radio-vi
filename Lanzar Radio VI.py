"""Arranca el servidor de Radio VI y conecta su web pública al túnel activo."""

from contextlib import contextmanager
from html import unescape
import json
import os
from pathlib import Path, PurePosixPath
import re
from shutil import which
from socket import create_connection
import subprocess
import sys
from time import monotonic, sleep, time_ns
from urllib.error import HTTPError
from urllib.parse import quote, unquote
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent
STATE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Radio VI"
LOCAL = "http://127.0.0.1:4175"
SITE = "https://impaul17.github.io/radio-vi/"
REPO_API = "https://api.github.com/repos/ImPaul17/radio-vi"
VARIABLE = "/actions/variables/RADIO_MEDIA_URL"
WORKFLOW = "/actions/workflows/pages.yml"
MEDIA = "media/radio-local/"
TUNNEL_URL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
TUNNEL_LOG = STATE / "lanzador-tunel.log"
MEDIA_LOG = STATE / "lanzador-audio.log"


class LaunchError(Exception):
    pass


@contextmanager
def launch_lock():
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "lanzador.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise LaunchError("Ya hay un lanzador de Radio VI en marcha.") from None
        yield


def audio_samples(catalog):
    samples = []
    for tracks in (catalog.get("afrobank", []), *reversed(list(catalog.values()))):
        for track in tracks:
            path = PurePosixPath(unquote(track["src"]))
            if path.is_absolute() or ".." in path.parts or path.suffix.lower() not in {".m4a", ".opus"}:
                continue
            sample = quote(path.as_posix(), safe="/")
            if sample not in samples and (ROOT / MEDIA / path).is_file():
                samples.append(sample)
                break
        if len(samples) == 2:
            break
    return samples


def media_ready(origin, catalog, samples):
    try:
        with urlopen(f"{origin}/{MEDIA}manifest.json", timeout=4) as response:
            if response.read(len(catalog) + 1) != catalog:
                return False
        for sample in samples:
            request = Request(f"{origin}/{MEDIA}{sample}", headers={"Range": "bytes=0-63"})
            with urlopen(request, timeout=4) as response:
                if response.status != 206 or not response.headers.get_content_type().startswith("audio/"):
                    return False
                if len(response.read(64)) != 64:
                    return False
        return True
    except (OSError, ValueError):
        return False


def wait_for(check, seconds, process=None):
    until = monotonic() + seconds
    while monotonic() < until and (process is None or process.poll() is None):
        result = check()
        if result:
            return result
        sleep(1)
    return None


def run_background(command, log, mode):
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
    with log.open(mode) as output:
        return subprocess.Popen(
            command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, **flags
        )


def ensure_server(ready):
    if ready(LOCAL):
        return
    try:
        with create_connection(("127.0.0.1", 4175), timeout=1):
            raise LaunchError("El puerto 4175 está ocupado por un servidor que no sirve este catálogo de Radio VI.")
    except OSError:
        pass
    print("Arrancando el servidor de audio…", flush=True)
    process = run_background([sys.executable, "-B", "serve.py", "--media-only", "--port", "4175"], MEDIA_LOG, "ab")
    if not wait_for(lambda: ready(LOCAL), 15, process):
        raise LaunchError(f"El servidor de audio no está disponible. Consulta {MEDIA_LOG}")


def published_origin():
    try:
        with urlopen(f"{SITE}?comprobar={time_ns()}", timeout=5) as response:
            html = response.read(500_000).decode("utf-8")
        match = re.search(r'<meta name="radio-media-url" content="([^"]*)"', html)
        return unescape(match[1]).rstrip("/") if match else None
    except (OSError, ValueError):
        return None


def cached_tunnel():
    if TUNNEL_LOG.is_file():
        with TUNNEL_LOG.open("rb") as log:
            match = TUNNEL_URL.search(log.read(32_768).decode("utf-8", errors="replace"))
        if match:
            return match[0]
    return None


def start_tunnel(ready):
    installed = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Programs" / "Radio VI Tunnel" / "cloudflared.exe"
    executable = str(installed) if installed.is_file() else which("cloudflared")
    if not executable:
        raise LaunchError("Falta cloudflared. Instálalo o colócalo en la carpeta Radio VI Tunnel.")
    print("Abriendo el túnel de Cloudflare…", flush=True)
    process = run_background(
        [executable, "tunnel", "--no-autoupdate", "--protocol", "http2", "--url", LOCAL], TUNNEL_LOG, "wb"
    )

    def available_tunnel():
        origin = cached_tunnel()
        return origin if origin and ready(origin) else None

    origin = wait_for(available_tunnel, 45, process)
    if not origin:
        if process.poll() is None:
            process.terminate()
        raise LaunchError(f"El túnel no está disponible. Consulta {TUNNEL_LOG}")
    return origin


def github_token():
    try:
        credentials = subprocess.run(
            ["git", "-c", "credential.interactive=never", "credential", "fill"],
            input="protocol=https\nhost=github.com\npath=ImPaul17/radio-vi.git\nusername=ImPaul17\n\n",
            cwd=ROOT,
            text=True,
            capture_output=True,
            timeout=15,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"},
        )
    except (OSError, subprocess.TimeoutExpired):
        credentials = None
    if credentials and credentials.returncode == 0:
        for line in credentials.stdout.splitlines():
            if line.startswith("password=") and line[9:]:
                return line[9:]
    raise LaunchError("Git no tiene una sesión de GitHub válida. Inicia sesión en Git como ImPaul17 y vuelve a abrir el lanzador.")


def github_request(token, path, *, method="GET", data=None):
    request = Request(
        REPO_API + path,
        data=json.dumps(data).encode() if data is not None else None,
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "Radio-VI-Lanzador",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urlopen(request, timeout=10) as response:
            body = response.read()
            return json.loads(body) if body else {}
    except HTTPError as error:
        if error.code == 404 and path == VARIABLE and method == "GET":
            return None
        raise LaunchError(f"GitHub rechazó {method} {path} (HTTP {error.code}). Comprueba la sesión y los permisos del repositorio.") from None
    except (OSError, ValueError):
        raise LaunchError("No se pudo completar la conexión con GitHub.") from None


def publish_origin(token, origin):
    print("Conectando GitHub Pages al túnel…", flush=True)
    variable = github_request(token, VARIABLE)
    payload = {"name": "RADIO_MEDIA_URL", "value": origin}
    if variable is None:
        github_request(token, "/actions/variables", method="POST", data=payload)
    elif variable["value"] != origin:
        github_request(token, VARIABLE, method="PATCH", data=payload)
    github_request(token, WORKFLOW + "/dispatches", method="POST", data={"ref": "main"})
    print("Esperando a GitHub Pages…", flush=True)
    if not wait_for(lambda: published_origin() == origin, 180):
        raise LaunchError("El túnel está activo, pero GitHub Pages aún no muestra la nueva dirección. Revisa la ejecución «Publicar Radio VI» en GitHub Actions.")


def launch():
    try:
        catalog = (ROOT / MEDIA / "manifest.json").read_bytes()
        samples = audio_samples(json.loads(catalog))
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise LaunchError("No se pudo leer el catálogo de música de Radio VI.") from None
    if not samples:
        raise LaunchError("El catálogo no contiene archivos de audio accesibles en este equipo.")

    def ready(origin):
        return media_ready(origin, catalog, samples)

    ensure_server(ready)
    live = published_origin()
    if live and TUNNEL_URL.fullmatch(live) and ready(live):
        return

    token = github_token()
    origin = cached_tunnel()
    if not origin or not ready(origin):
        origin = start_tunnel(ready)
    publish_origin(token, origin)
    if not ready(origin):
        raise LaunchError("La web ya apunta al túnel, pero el audio dejó de responder. Vuelve a ejecutar el lanzador.")


if __name__ == "__main__":
    try:
        with launch_lock():
            launch()
        print(f"Radio VI está disponible en {SITE}")
    except (LaunchError, OSError) as error:
        print(f"No se pudo iniciar Radio VI. {error}", file=sys.stderr)
        if sys.stdin.isatty():
            input("Pulsa Intro para cerrar.")
        sys.exit(1)
