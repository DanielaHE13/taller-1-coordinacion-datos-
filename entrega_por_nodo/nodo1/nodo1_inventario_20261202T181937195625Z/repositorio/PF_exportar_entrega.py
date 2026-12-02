"""Exporta código y evidencias del repositorio sin cambiar servicios ni hacer push.

Omite configuración privada, bases de datos, claves y respaldos. Debe revisarse
manualmente el contenido visible de imágenes, PDF y otros documentos binarios.
"""
import argparse
import ast
from datetime import datetime, timezone
import fnmatch
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import zipfile

CARPETAS = {"coordinador", "agentes", "taller2", "config", "scripts", "pruebas",
            "docs", "documentacion", "evidencias", "protocolos", "tests"}
OMITIR_DIR = {".git", ".ssh", ".venv", "venv", "env", "__pycache__", "node_modules",
              "datos", "data", "backups", "respaldos", "respaldos_taller", "tmp", "temp",
              ".pytest_cache", ".mypy_cache"}
TEXTO = {".py", ".sh", ".json", ".yaml", ".yml", ".proto", ".md", ".txt", ".log",
         ".csv", ".jsonl", ".toml", ".ini", ".cfg", ".dockerignore"}
BINARIOS = {".png", ".jpg", ".jpeg", ".pdf", ".docx", ".pptx", ".svg"}
CLAVES = r"(?:RABBITMQ_DEFAULT_PASS|RABBITMQ_PASSWORD|REDIS_PASSWORD|TALLER_TOKEN|password|requirepass|masterauth)"
PATRON_CAMPO = re.compile(r"^\s*(?:-\s*)?[\"']?(" + CLAVES + r")[\"']?\s*[:=]\s*(.+)$", re.I)


def privado(ruta):
    nombre = ruta.name.lower()
    if any(p.lower() in OMITIR_DIR or p.lower().startswith("respaldo") for p in ruta.parts[:-1]):
        return True
    if nombre.startswith(".env") and nombre not in {".env.example", ".env.sample"}:
        return True
    return (nombre.endswith((".pem", ".key", ".rdb", ".aof", ".sqlite", ".sqlite3", ".db", ".tar", ".gz", ".zip"))
            or ".local." in nombre or nombre.endswith(".local")
            or nombre in {"id_rsa", "id_ed25519", "id_ecdsa", "authorized_keys", "known_hosts"}
            or "password" in nombre or "credential" in nombre or "secret" in nombre)


def tipo_candidato(relativo):
    if privado(relativo):
        return None
    partes = relativo.parts
    nombre = relativo.name.lower()
    if len(partes) > 1 and partes[0].lower() not in CARPETAS:
        return None
    if len(partes) == 1:
        permitido = (nombre.startswith(("readme", "dockerfile", "docker-compose", "compose.", "requirements", "pf_"))
                     or nombre in {".gitignore", ".dockerignore", ".env.example", ".env.sample", "pyproject.toml", "license", "licencia"})
        if not permitido:
            return None
    if partes[0].lower() == "config" and not (
        nombre.endswith((".proto", ".schema.json")) or ".example." in nombre or ".sample." in nombre
    ):
        return None
    if relativo.suffix.lower() in BINARIOS:
        return "binario"
    if relativo.suffix.lower() in TEXTO or nombre.startswith("dockerfile") or nombre in {".gitignore", ".dockerignore", ".env.example", ".env.sample", "license", "licencia"}:
        return "texto"
    return None


def secretos_conocidos(raiz):
    valores = set()
    env = raiz / ".env"
    if env.is_file():
        for linea in env.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            linea = re.sub(r"^\s*export\s+", "", linea).strip()
            clave, separador, valor = linea.partition("=")
            if separador and any(x in clave.upper() for x in ("PASSWORD", "TOKEN", "SECRET")):
                try:
                    partes = shlex.split(valor, comments=True)
                    if len(partes) == 1 and len(partes[0]) >= 8 and "$" not in partes[0]:
                        valores.add(partes[0])
                except ValueError:
                    pass
    for nombre in ("taller2/config/rabbitmq.password.local", "config/rabbitmq.password.local"):
        ruta = raiz / nombre
        if ruta.is_file():
            valor = ruta.read_text(encoding="utf-8", errors="replace").strip()
            if len(valor) >= 8:
                valores.add(valor)
    for nombre in ("config/redis.local.conf", "config/redis.docker.local.conf"):
        ruta = raiz / nombre
        if ruta.is_file():
            for linea in ruta.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    partes = shlex.split(linea, comments=True)
                    if len(partes) == 2 and partes[0].lower() in {"requirepass", "masterauth"} and len(partes[1]) >= 8:
                        valores.add(partes[1])
                except ValueError:
                    pass
    return valores


def motivo_sensible(texto, sufijo, conocidos):
    if re.search(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----", texto):
        return "marca de clave privada"
    if any(valor in texto for valor in conocidos):
        return "coincidencia con una credencial local; contenido omitido"
    if re.search(r"\bamqps?://[^\s/:]+:[^\s@]+@", texto, re.I):
        return "URL de broker con credencial; revisar antes de publicar"
    for linea in texto.splitlines():
        encontrado = PATRON_CAMPO.match(linea)
        if not encontrado:
            continue
        valor = encontrado.group(2).strip()
        if sufijo == ".py":
            try:
                valor = ast.literal_eval(valor)
            except (SyntaxError, ValueError):
                continue
            if not isinstance(valor, str):
                continue
        else:
            valor = valor.strip("\"'")
        if not valor or valor.lower() in {"null", "none", "~"}:
            continue
        if "${" in valor and ":-" not in valor:
            continue
        if valor.startswith(("$", "<")) and ":-" not in valor:
            continue
        if re.match(r"^(CAMBIAR|COMPLETAR|REEMPLAZAR|YOUR_|CHANGE_ME)", valor, re.I):
            continue
        return "posible credencial literal; revisar antes de publicar"
    return None


def git_dato(raiz, argumentos):
    try:
        resultado = subprocess.run(["git", "-C", str(raiz), *argumentos],
                                   capture_output=True, text=True, timeout=10)
        return resultado.stdout.strip() if resultado.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def exportar(raiz, salida, rol, host, limite_mb=25):
    raiz, salida = raiz.resolve(), salida.resolve()
    if salida == raiz or salida.is_relative_to(raiz):
        raise ValueError("La carpeta de salida debe quedar fuera del repositorio")
    conocidos = secretos_conocidos(raiz)
    incluidos, excluidos, revision = [], [], []
    for carpeta, directorios, archivos in os.walk(raiz, followlinks=False):
        actual = Path(carpeta)
        if actual == raiz:
            directorios[:] = sorted(d for d in directorios if d.lower() in CARPETAS and not (actual / d).is_symlink())
        else:
            directorios[:] = sorted(d for d in directorios if d.lower() not in OMITIR_DIR and not d.lower().startswith("respaldo") and not (actual / d).is_symlink())
        for nombre in sorted(archivos):
            archivo = actual / nombre
            relativo = archivo.relative_to(raiz)
            if archivo.is_symlink():
                continue
            tipo = tipo_candidato(relativo)
            if not tipo:
                continue
            if archivo.stat().st_size > limite_mb * 1024 * 1024:
                excluidos.append({"ruta": relativo.as_posix(), "motivo": f"supera {limite_mb} MB"})
                continue
            if tipo == "texto":
                texto = archivo.read_text(encoding="utf-8-sig", errors="replace")
                motivo = motivo_sensible(texto, archivo.suffix.lower(), conocidos)
                if motivo:
                    excluidos.append({"ruta": relativo.as_posix(), "motivo": motivo})
                    continue
            else:
                revision.append(relativo.as_posix())
            incluidos.append((archivo, relativo.as_posix()))
    if not incluidos:
        raise ValueError("No hay archivos públicos elegibles; revisa la carpeta de origen")
    salida.mkdir(parents=True, exist_ok=True, mode=0o700 if os.name == "posix" else 0o777)
    marca = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    etiqueta = f"{host}_{rol}_{marca}"
    destino = salida / (etiqueta + ".zip")
    metadatos = {
        "alcance": "Copia de código y evidencias; no certifica que todos los archivos incluidos estén desplegados",
        "origen": host, "rol_declarado": rol, "carpeta_origen": str(raiz),
        "fecha_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": git_dato(raiz, ["rev-parse", "HEAD"]),
        "git_rama": git_dato(raiz, ["symbolic-ref", "-q", "--short", "HEAD"]) or "sin rama o sin Git",
        "archivos_incluidos": [r for _, r in incluidos],
        "excluidos_para_revision": excluidos,
        "binarios_requieren_revision_visual": revision,
        "omitidos_por_diseno": [".env y configuración local", "claves privadas", "datos y bases", "respaldos", ".git y dependencias"],
        "advertencia": "El filtro no garantiza ausencia de secretos. Revisar los archivos y las imágenes antes de publicar. Revisar excluidos para no perder componentes necesarios.",
    }
    with zipfile.ZipFile(destino, "x", compression=zipfile.ZIP_DEFLATED) as paquete:
        for archivo, relativo in incluidos:
            paquete.write(archivo, etiqueta + "/repositorio/" + relativo)
        paquete.writestr(etiqueta + "/REVISION_EXPORTACION.json", json.dumps(metadatos, indent=2, ensure_ascii=False))
    if os.name == "posix":
        destino.chmod(0o600)
    return destino, metadatos


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rol", required=True, choices=("inventario", "agente", "coordinador", "broker"))
    parser.add_argument("--salida", type=Path, default=Path.home() / "entrega_parcial")
    args = parser.parse_args()
    host = re.sub(r"[^A-Za-z0-9_-]", "_", __import__("socket").gethostname().split(".")[0])
    ruta, datos = exportar(Path.cwd(), args.salida, args.rol, host)
    print("EXPORTACION_CREADA:", ruta)
    print("ARCHIVOS_INCLUIDOS:", len(datos["archivos_incluidos"]))
    print("EXCLUIDOS_PARA_REVISION:", len(datos["excluidos_para_revision"]))
    print("BINARIOS_PARA_REVISION_VISUAL:", len(datos["binarios_requieren_revision_visual"]))
    print("Revisa REVISION_EXPORTACION.json dentro del ZIP y las capturas antes de publicar.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as error:
        raise SystemExit(str(error))
