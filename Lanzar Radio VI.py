"""Arranca el servidor de Radio VI y conecta su web pública al túnel activo."""

from contextlib import ExitStack, contextmanager
from html import unescape
import json
import os
from pathlib import Path, PurePosixPath
import re
from shutil import which
from socket import create_connection
import sqlite3
import subprocess
import sys
from time import monotonic, sleep, time_ns
from urllib.error import HTTPError
from urllib.parse import quote, unquote
from urllib.request import Request, urlopen

from managed_stations import ManagedStations


ROOT = Path(__file__).resolve().parent
STATE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Radio VI"
PORT = 4175
LOCAL = f"http://127.0.0.1:{PORT}"
SITE = "https://impaul17.github.io/radio-vi/"
REPO_API = "https://api.github.com/repos/ImPaul17/radio-vi"
VARIABLE = "/actions/variables/RADIO_MEDIA_URL"
WORKFLOW = "/actions/workflows/pages.yml"
MEDIA = "media/radio-local/"
TUNNEL_URL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
TUNNEL_LOG = STATE / "lanzador-tunel.log"
MEDIA_LOG = STATE / "lanzador-audio.log"
SERVER_ARGS = ("-B", "serve.py", "--media-only", "--port", str(PORT))
TUNNEL_ARGS = ("tunnel", "--no-autoupdate", "--protocol", "http2", "--url", LOCAL)
HIDE_CONSOLE = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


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
            source = track.get("src")
            if not isinstance(source, str) or not source:
                continue
            path = PurePosixPath(unquote(source))
            if path.is_absolute() or ".." in path.parts or path.suffix.lower() not in {".m4a", ".opus"}:
                continue
            sample = quote(path.as_posix(), safe="/")
            if sample not in samples and (ROOT / MEDIA / path).is_file():
                samples.append(sample)
                break
        if len(samples) == 2:
            break
    return samples


def read_catalog():
    try:
        try:
            catalog = (ROOT / MEDIA / "manifest.json").read_bytes()
        except FileNotFoundError:
            catalog = b"{}"
        samples = audio_samples(json.loads(catalog))
        if not samples:
            for path in ManagedStations(ROOT).audio_paths():
                if path.resolve() == path and path.is_file() and path.stat().st_size >= 64:
                    samples.append(quote(path.relative_to(ROOT / MEDIA).as_posix(), safe="/"))
                    break
    except (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error):
        raise LaunchError("No se pudo leer el catálogo de música de Radio VI.") from None
    return catalog, samples


def legacy_server_matches():
    try:
        catalog = (ROOT / MEDIA / "manifest.json").read_bytes()
        with urlopen(f"{LOCAL}/{MEDIA}manifest.json", timeout=2) as response:
            return response.read(len(catalog) + 1) == catalog
    except (OSError, ValueError):
        return False


def server_health(origin):
    try:
        try:
            response = urlopen(f"{origin}/api/health", timeout=4)
        except HTTPError as error:
            if error.code != 503:
                error.close()
                return None
            response = error
        with response:
            health = json.loads(response.read(2048))
    except (OSError, ValueError):
        return None
    if isinstance(health, dict) and health.get("service") == "radio-vi" and health.get("private") is True:
        return health


def media_ready(origin):
    health = server_health(origin)
    return health is not None and health.get("ready") is True


def wait_for(check, seconds, process=None):
    until = monotonic() + seconds
    while monotonic() < until and (process is None or process.poll() is None):
        result = check()
        if result:
            return result
        sleep(1)
    return None


def run_background(command, log, mode):
    flags = HIDE_CONSOLE if os.name == "nt" else {"start_new_session": True}
    with log.open(mode) as output:
        return subprocess.Popen(
            command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, **flags
        )


def report(progress, message):
    if progress is not None:
        progress(message)
    elif sys.stdout is not None:
        print(message, flush=True)


def ensure_server(ready, progress=None, python_executable=None):
    if ready(LOCAL):
        return
    try:
        with create_connection(("127.0.0.1", PORT), timeout=1):
            occupied = True
    except OSError:
        occupied = False
    if occupied:
        if os.name != "nt" or not legacy_server_matches():
            raise LaunchError("El puerto 4175 está ocupado y la radio privada no responde.")
        server = next((record for record in radio_processes() if record["listener"]), None)
        if server is None:
            raise LaunchError("No se pudo identificar el servidor de Radio VI para actualizarlo.")
        report(progress, "Activando el acceso privado en el servidor…")
        with verified_process(server) as stop:
            stop()
    if python_executable is None:
        python_executable = which("python.exe") if getattr(sys, "frozen", False) else sys.executable
    if not python_executable:
        raise LaunchError("No se encontró Python en este equipo para arrancar el servidor de audio.")
    report(progress, "Arrancando el servidor de audio…")
    process = run_background([python_executable, *SERVER_ARGS], MEDIA_LOG, "ab")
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


def tunnel_executable():
    installed = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Programs" / "Radio VI Tunnel" / "cloudflared.exe"
    return str(installed) if installed.is_file() else which("cloudflared")


def start_tunnel(ready, progress=None):
    executable = tunnel_executable()
    if not executable:
        raise LaunchError("Falta cloudflared. Instálalo o colócalo en la carpeta Radio VI Tunnel.")
    if os.name == "nt":
        # A stale tunnel can still be running after its public address stops responding.
        for record in radio_processes():
            if not record["listener"]:
                with verified_process(record) as terminate:
                    terminate()
    report(progress, "Abriendo el túnel de Cloudflare…")
    process = run_background([executable, *TUNNEL_ARGS], TUNNEL_LOG, "wb")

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
            **HIDE_CONSOLE,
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


def publish_origin(token, origin, progress=None):
    report(progress, "Conectando GitHub Pages al túnel…")
    variable = github_request(token, VARIABLE)
    payload = {"name": "RADIO_MEDIA_URL", "value": origin}
    if variable is None:
        github_request(token, "/actions/variables", method="POST", data=payload)
    elif variable["value"] != origin:
        github_request(token, VARIABLE, method="PATCH", data=payload)
    github_request(token, WORKFLOW + "/dispatches", method="POST", data={"ref": "main"})
    report(progress, "Esperando a GitHub Pages…")
    if not wait_for(lambda: published_origin() == origin, 180):
        raise LaunchError("El túnel está activo, pero GitHub Pages aún no muestra la nueva dirección. Revisa la ejecución «Publicar Radio VI» en GitHub Actions.")


def launch(*, progress=None, python_executable=None):
    with launch_lock():
        _launch(progress, python_executable)


def _launch(progress, python_executable):
    _, samples = read_catalog()
    if not samples:
        raise LaunchError("El catálogo no contiene archivos de audio accesibles en este equipo.")

    ensure_server(media_ready, progress, python_executable)
    live = published_origin()
    if live and TUNNEL_URL.fullmatch(live) and media_ready(live):
        return

    token = github_token()
    origin = cached_tunnel()
    if not origin or not media_ready(origin):
        origin = start_tunnel(media_ready, progress)
    publish_origin(token, origin, progress)
    if not media_ready(origin):
        raise LaunchError("La web ya apunta al túnel, pero el audio dejó de responder. Vuelve a ejecutar el lanzador.")


def get_status():
    live = published_origin()
    if live and TUNNEL_URL.fullmatch(live) and media_ready(live):
        return "online", "La radio privada está en línea."
    if media_ready(LOCAL):
        return "local", "Servidor privado activo. El enlace público todavía no está conectado."
    if legacy_server_matches():
        return "error", "Pulsa Encender para actualizar el servidor y activar el acceso privado."
    return "offline", "Radio VI no está emitiendo."


def windows_processes():
    script = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$owners = @(Get-NetTCPConnection -LocalAddress '127.0.0.1','0.0.0.0' -LocalPort __PORT__ -State Listen -ErrorAction SilentlyContinue |
    Select-Object -ExpandProperty OwningProcess -Unique)
$processes = @(Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" | Where-Object CommandLine -Like '*http://127.0.0.1:__PORT__*')
foreach ($owner in $owners) { $processes += Get-CimInstance Win32_Process -Filter "ProcessId=$owner" }
$snapshot = @(foreach ($process in $processes) {
    if ($null -eq $process) { continue }
    $current = Get-Process -Id $process.ProcessId -ErrorAction SilentlyContinue
    if ($null -eq $current -or $null -eq $current.StartTime) { continue }
    $created = $current.StartTime.ToFileTimeUtc()
    if ([Math]::Abs($created - $process.CreationDate.ToFileTimeUtc()) -ge 10) { continue }
    [pscustomobject]@{
        id = $process.ProcessId
        name = $process.Name
        executable = $process.ExecutablePath
        command = $process.CommandLine
        created = $created
        listener = $process.ProcessId -in $owners
    }
})
foreach ($owner in $owners) {
    if ($owner -notin $snapshot.id) { throw 'No se pudo identificar el proceso que escucha en el puerto.' }
}
ConvertTo-Json -InputObject $snapshot -Compress
""".replace("__PORT__", str(PORT))
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, encoding="utf-8", check=True, timeout=12, **HIDE_CONSOLE,
        )
        return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise LaunchError("No se pudo verificar qué procesos pertenecen a Radio VI.") from None


def command_args(process):
    if not process.get("command"):
        return []
    # These launcher commands use only double quotes, to protect paths that contain spaces.
    return [argument.strip('"') for argument in re.findall(r'"[^"]*"|[^\s"]+', process["command"])]


def is_radio_server(process):
    arguments = command_args(process)[1:]
    if process["name"].lower() not in {"python.exe", "pythonw.exe"}:
        return False
    if arguments[:1] == ["-B"]:
        arguments = arguments[1:]
    if len(arguments) != 4 or arguments[1:] != list(SERVER_ARGS[2:]):
        return False
    script = Path(arguments[0])
    return script == Path("serve.py") or script.is_absolute() and script == ROOT / "serve.py"


def radio_processes():
    records = windows_processes()
    listeners = [record for record in records if record["listener"]]
    if listeners:
        if len(listeners) != 1 or not is_radio_server(listeners[0]) or not (server_health(LOCAL) or legacy_server_matches()):
            raise LaunchError("No se pudo verificar que el servidor del puerto 4175 pertenezca a Radio VI.")

    executable = tunnel_executable()
    tunnels = [
        record for record in records
        if executable and record.get("executable") and Path(record["executable"]) == Path(executable)
        and command_args(record)[1:] == list(TUNNEL_ARGS)
    ]
    if len(tunnels) > 1:
        raise LaunchError("Hay varios túneles para el puerto 4175. No se puede identificar el de Radio VI.")
    return tunnels + listeners


@contextmanager
def verified_process(record):
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    kernel.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD

    terminate, query, synchronize = 0x0001, 0x1000, 0x00100000
    handle = kernel.OpenProcess(terminate | query | synchronize, False, record["id"])
    if not handle:
        raise LaunchError("El proceso de Radio VI cambió o Windows no permite cerrarlo. Vuelve a comprobar el estado.")
    try:
        times = tuple(wintypes.FILETIME() for _ in range(4))
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in times)):
            raise LaunchError("No se pudo leer la identidad del proceso de Radio VI.")
        created = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        if created != record["created"]:
            raise LaunchError("El proceso de Radio VI cambió antes de apagarlo. Vuelve a comprobar el estado.")

        def terminate_verified():
            if kernel.WaitForSingleObject(handle, 0) == 0:
                return
            kernel.TerminateProcess(handle, 0)
            if kernel.WaitForSingleObject(handle, 5000) != 0:
                raise LaunchError(f"Windows no pudo cerrar el proceso {record['name']} de Radio VI.")

        yield terminate_verified
    finally:
        kernel.CloseHandle(handle)


def shutdown():
    if os.name != "nt":
        raise LaunchError("El apagado automático de Radio VI está disponible en Windows.")
    with launch_lock(), ExitStack() as stack:
        stop = [stack.enter_context(verified_process(record)) for record in radio_processes()]
        for terminate in stop:
            terminate()


if __name__ == "__main__":
    try:
        launch()
        print(f"Radio VI está disponible en {SITE}")
    except (LaunchError, OSError) as error:
        print(f"No se pudo iniciar Radio VI. {error}", file=sys.stderr)
        if sys.stdin.isatty():
            input("Pulsa Intro para cerrar.")
        sys.exit(1)
