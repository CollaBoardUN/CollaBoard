#!/usr/bin/env python3
"""Empaqueta la rama R3 y restaura el árbol en una VM sin publicar Git."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile


BRANCH = "feat/p4-Marlon-tarea"
BASE = "c1557b80b43a3092bb347a975adeed18074e8212"
PATCH = ("diff", "--binary", "--full-index", "--no-ext-diff", "--no-textconv", "--no-renames", "HEAD", "--")
TRACKED = {
    "chat-module/src/main/java/edu/collaboard/chat/service/ChatService.java",
    "docker-compose.yml", "security-tests/s3_segmentacion.py",
    *(f"pixels-module/pixel-backend/src/{name}.rs" for name in ("db", "main", "models", "routes", "state")),
}
NEW_FILES = {
    "chat-module/src/test/java/edu/collaboard/chat/ChatR3IntegrationTest.java",
    "docker-compose.r3.yml", "docker-compose.r3-control.yml", "docker-compose.r3-benchmark.yml",
    "pixels-module/pixel-backend/Dockerfile.r3",
    "security-tests/r3_mongo_cluster.py", "security-tests/r3_regression.sh",
}
NEW_DIRS = ("mongo/r3/", "rendimiento/r3/", "pixels-module/pixel-backend/src/db/",
            "docs/p4/evidencia/R3/")
BLOCKED = {"node_modules", "__pycache__", "target", ".venv", ".cache", ".ssh", ".aws", ".codex"}
PRIVATE = re.compile(
    rb"-----BEGIN (?:OPENSSH |RSA |EC |DSA |ENCRYPTED )?PRIVATE KEY-----"
    rb"|(?<!\w)gh[pousr]_[A-Za-z0-9]{36,}(?!\w)|(?<!\w)sk-(?:proj-|ant-)[A-Za-z0-9_-]{30,}(?!\w)"
)
REPORTS = {"prompt20": "R3-UNIX-ENVIRONMENT-REPORT.md", "prompt20-1": "R3-AZURE-ENVIRONMENT-REPORT.md"}
HISTORICAL_CACHE = "scripts/__pycache__/migrate_p1_to_userdb_boarddb.cpython-314.pyc"


def ensure(condition, message):
    if not condition:
        raise RuntimeError(message)


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *map(str, args)], check=True, stdout=subprocess.PIPE).stdout


def fields(data):
    return [value for value in data.decode("utf-8").split("\0") if value]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def secret_path(name):
    parts = PurePosixPath(name).parts
    return any(
        part.lower() in BLOCKED or part.lower() in {"id_rsa", "id_ed25519", "credentials", "secrets.json"}
        or (part.lower().startswith(".env") and part.lower() != ".env.example")
        or part.lower().endswith((".key", ".pem", ".p12", ".pfx", ".pyc"))
        for part in parts
    )


def selected(name, tag):
    generated = (f"docs/p4/evidencia/R3/{tag}-", f"docs/p4/{REPORTS[tag]}")
    return (not secret_path(name) and not name.startswith(generated)
            and (name in NEW_FILES or name.startswith(NEW_DIRS)
                 or (name.startswith("docs/p4/R3-") and name.endswith(".md"))))


def verify_ref(repo):
    ensure(git(repo, "branch", "--show-current").decode().strip() == BRANCH, "rama inesperada")
    ensure(git(repo, "rev-parse", "HEAD").decode().strip() == BASE, "HEAD distinto de la base esperada")
    ensure(not git(repo, "diff", "--cached", "--name-only"), "el índice contiene cambios preparados")


def pack(repo, package, tag):
    verify_ref(repo)
    changed = sorted(fields(git(repo, "diff", "--name-only", "-z", "--no-renames", "HEAD", "--")))
    ensure(set(changed) <= TRACKED, "el diff incluye archivos rastreados fuera de la selección R3")
    # Se revisa la ascendencia antes de transportar cualquier objeto.
    history = set(fields(git(repo, "log", "--format=", "--name-only", "-z", BRANCH, "--")))
    suspicious = [name for name in history if secret_path(name.lstrip("\n")) and name.lstrip("\n") != HISTORICAL_CACHE]
    ensure(not suspicious, "rutas potencialmente privadas en el historial de la rama")
    private_history = git(repo, "log", "--format=%h", "-G",
                          "BEGIN ((OPENSSH|RSA|EC|DSA|ENCRYPTED) )?PRIVATE KEY-----|gh[pousr]_[[:alnum:]]{36,}|sk-(proj|ant)-[[:alnum:]_-]{30,}",
                          BRANCH, "--")
    ensure(not private_history.strip(), "posible material privado en la ascendencia de Git")
    entries = [line.partition(b" ") for line in git(repo, "rev-list", "--objects", BRANCH).splitlines()]
    omitted = [oid for oid, _, path in entries if path == HISTORICAL_CACHE.encode()]
    head = git(repo, "ls-tree", "-r", BRANCH)
    ensure(not any(oid in head for oid in omitted), "una caché histórica todavía existe en HEAD")
    included = [oid for oid, _, path in entries if path != HISTORICAL_CACHE.encode()]
    package.mkdir(parents=True, exist_ok=False)
    with (package / "history.pack").open("xb") as output:
        subprocess.run(["git", "-C", str(repo), "pack-objects", "--stdout", "--no-reuse-delta"],
                       input=b"\n".join(included) + b"\n", stdout=output, check=True)
    patch = git(repo, *PATCH)
    ensure(not PRIVATE.search(patch), "firma de material privado en el parche")
    (package / "r3.patch").write_bytes(patch)
    records = []
    candidates = sorted(name for name in fields(git(repo, "ls-files", "-z", "--others", "--exclude-standard"))
                        if selected(name, tag))
    with ZipFile(package / "r3-untracked.zip", "x", compression=ZIP_DEFLATED) as archive:
        for name in candidates:
            path = repo / name
            ensure(path.is_file() and not path.is_symlink(), f"se esperaba archivo regular: {name}")
            original = path.read_bytes()
            ensure(not PRIVATE.search(original), f"firma de material privado en {name}")
            operational = path.suffix in {".sh", ".py", ".js", ".yml", ".yaml"} or "Dockerfile" in path.name
            payload = original.replace(b"\r\n", b"\n") if operational else original
            if operational:
                ensure(b"\r" not in payload, f"retorno de carro inesperado en {name}")
                payload.decode("utf-8")
            execute = path.suffix == ".sh" or payload.startswith(b"#!/usr/bin/env python3\n")
            mode = "0755" if execute else "0644"
            archive.writestr(name, payload)
            records.append(dict(path=name, sha256=sha(payload), source_sha256=sha(original),
                                bytes=len(payload), posix_mode=mode, lf=operational))
    (package / "transfer_unix.py").write_bytes(Path(__file__).read_bytes())
    artifacts = {name: file_digest(package / name)
                 for name in ("history.pack", "r3.patch", "r3-untracked.zip", "transfer_unix.py")}
    manifest = {"branch": BRANCH, "base": BASE, "evidence_tag": tag, "tracked_changes": changed, "new_files": records,
                "artifacts": artifacts, "history_scope": "ancestry of refs/heads/" + BRANCH,
                "excluded_history_objects": {oid.decode(): HISTORICAL_CACHE for oid in omitted}}
    (package / "manifest.json").write_bytes((json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode())
    print("manifest_sha256=" + file_digest(package / "manifest.json"))
    print(f"archivos nuevos={len(records)} modificados={len(changed)}")
    print(f"blobs históricos de caché omitidos={len(omitted)}")


def restore(package, expected_sha):
    ensure(os.name == "posix", "la restauración requiere Linux")
    ensure(re.fullmatch(r"[a-f0-9]{64}", expected_sha), "formato SHA-256 inválido")
    ensure(file_digest(package / "manifest.json") == expected_sha, "SHA-256 del manifiesto incorrecto")
    manifest = json.loads((package / "manifest.json").read_bytes())
    tag = manifest.get("evidence_tag", "prompt20")
    ensure(tag in REPORTS, "etiqueta de evidencia desconocida")
    ensure(manifest["branch"] == BRANCH and manifest["base"] == BASE, "referencia no autorizada")
    target = Path.home() / "CollaBoard"
    ensure(not target.exists() and not target.is_symlink(), "el destino ya existe y se dejó intacto")
    for name, digest in manifest["artifacts"].items():
        ensure(file_digest(package / name) == digest, f"artefacto alterado: {name}")
    repo = package / "checkout"
    ensure(not repo.exists() and not repo.is_symlink(), "checkout intermedio existente")
    subprocess.run(["git", "init", "--initial-branch", BRANCH, str(repo)], check=True)
    git(repo, "config", "core.autocrlf", "false")
    git(repo, "config", "core.repositoryformatversion", "1")
    git(repo, "config", "extensions.partialClone", "transfer-offline")
    with (package / "history.pack").open("rb") as packfile:
        subprocess.run(["git", "-C", str(repo), "index-pack", "--stdin", "--promisor"],
                       stdin=packfile, check=True)
    git(repo, "update-ref", "refs/heads/" + BRANCH, BASE)
    missing = {line[1:].decode() for line in git(repo, "rev-list", "--objects", "--missing=print", "HEAD").splitlines()
               if line.startswith(b"?")}
    ensure(missing == set(manifest["excluded_history_objects"]), "objetos históricos ausentes fuera de la exclusión")
    git(repo, "read-tree", "HEAD")
    git(repo, "checkout-index", "--all")
    verify_ref(repo)
    git(repo, "fsck", "--connectivity-only", "--no-dangling")
    git(repo, "apply", "--check", "--binary", package / "r3.patch")
    git(repo, "apply", "--binary", package / "r3.patch")
    ensure(sha(git(repo, *PATCH)) == manifest["artifacts"]["r3.patch"], "el diff restaurado difiere")
    with ZipFile(package / "r3-untracked.zip") as archive:
        records = manifest["new_files"]
        ensure(len(archive.namelist()) == len(records)
               and set(archive.namelist()) == {record["path"] for record in records}, "selección ZIP incorrecta")
        for record in records:
            name = record["path"]
            relative = PurePosixPath(name)
            ensure(selected(name, tag) and not relative.is_absolute() and ".." not in relative.parts, "ruta inadmisible")
            payload = archive.read(name)
            ensure(sha(payload) == record["sha256"], f"SHA-256 inválido para {name}")
            path = repo / name
            ensure(path.resolve().is_relative_to(repo.resolve()), f"ruta fuera del checkout: {name}")
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as output:
                output.write(payload)
            mode = int(record["posix_mode"], 8)
            path.chmod(mode)
            ensure(file_digest(path) == record["sha256"] and path.stat().st_mode & 0o777 == mode,
                   f"contenido o permisos inválidos: {name}")
            if record["lf"]:
                ensure(b"\r" not in payload, f"texto operativo RFC LF inválido: {name}")
            if name.endswith(".sh"):
                subprocess.run(["bash", "-n", path], check=True)
    # Estas copias son los propios artefactos de verificación, quedan fuera de su universo para evitar autorreferencia.
    evidence = repo / "docs/p4/evidencia/R3"
    with (evidence / f"{tag}-manifiesto-transferencia.json").open("xb") as output:
        output.write((package / "manifest.json").read_bytes())
    verification = {"branch": BRANCH, "head": BASE, "manifest_sha256": expected_sha,
                    "tracked_changes": len(manifest["tracked_changes"]), "new_files": len(records),
                    "git_pack_connected": True, "omitted_historical_cache_blobs": len(missing),
                    "patch_roundtrip": True, "file_hashes_modes_lf": True}
    with (evidence / f"{tag}-verificacion-transferencia.json").open("x", encoding="utf-8") as output:
        json.dump(verification, output, indent=2)
        output.write("\n")
    subprocess.run(["mv", "--no-clobber", "-T", repo, target], check=True)
    ensure(not repo.exists() and target.exists(), "el destino apareció durante la transferencia")
    verify_ref(target)
    print(json.dumps(verification))
    print(f"destino={target}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    pack_args = sub.add_parser("pack")
    pack_args.add_argument("--repo", type=Path, required=True)
    pack_args.add_argument("--package", type=Path, required=True)
    pack_args.add_argument("--tag", choices=REPORTS, default="prompt20")
    restore_args = sub.add_parser("restore")
    restore_args.add_argument("--package", type=Path, required=True)
    restore_args.add_argument("--manifest-sha256", required=True)
    args = parser.parse_args()
    try:
        if args.action == "pack":
            pack(args.repo.resolve(), args.package.resolve(), args.tag)
        else:
            restore(args.package.resolve(), args.manifest_sha256)
    except (RuntimeError, OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
