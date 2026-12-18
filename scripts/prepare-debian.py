#!/usr/bin/python3
"""Prepara árvores de build Debian autônomas em diretório privado vazio.

Equivalente Debian de scripts/prepare-arch.py + make-source-tarball.sh do
projeto Arch. Não instala pacotes e não executa nada do payload: só copia,
gera tarballs orig determinísticos e verifica SHA-256.

    python3 scripts/prepare-debian.py <dest> [--vendor DIR] [--ref HEAD]
    python3 scripts/prepare-debian.py --register-orig-hash [--ref HEAD]

O resultado em <dest> é, para cada pacote:

    <pkg>_<upstream-version>.orig.tar.xz   tarball orig determinístico
    <pkg>-<upstream-version>/              árvore de build (fonte + debian/)

A fonte do pacote principal vem de `git archive <ref>`: alterações não
commitadas FAZEM A PREPARAÇÃO FALHAR (fail closed) — o tarball orig deve ser
gerado de um commit limpo. `vendor/` é a única exceção local, por ser
gitignored. Antes de montar qualquer árvore, o script reprova se
`git ls-files` contiver payload proibido (vendor/, binários, .deb, orig).

A construção acontece DEPOIS, em máquina Debian/Ubuntu (esta estação
CachyOS não tem dpkg/debhelper):

    cd <dest>/<pkg>-<versao> && dpkg-buildpackage -us -uc -b

Integridade (mesmo modelo do Arch):
  * pacote principal: o sha256 do tarball orig é pinado em
    packaging/debian/advbr-websigner/orig.sha256. Se a fonte mudar, a
    preparação FALHA até que o hash seja revisto e regravado com
    --register-orig-hash. packaging/ não entra no tarball, então não há
    ciclo de hash.
  * componentes: cada arquivo do payload é verificado contra
    packaging/debian/<pkg>/SHA256SUMS (versionado; o payload proprietário
    em vendor/ NUNCA entra no Git).
"""
import argparse
import hashlib
import io
import lzma
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging" / "debian"
MAIN_PKG = "advbr-websigner"
COMPONENT_PKGS = ["advbr-safesign", "advbr-softplan", "advbr-certisign", "advbr-native"]

# O que não pertence ao tarball orig do pacote principal. Espelha
# make-source-tarball.sh do Arch: referência antiga, artefatos, o próprio
# empacotamento (loop de hash) e os documentos que registram hashes.
PRUNE = [
    "reference",
    "dist",
    ".gitignore",
    "packaging",
    # Defesa em profundidade na raiz: se um payload for commitado por acidente,
    # ainda assim não entra no tarball. integrations/components/ NÃO é afetado.
    "vendor",
    "components",
    "pkg",
    "docs/AUDIT_HANDOFF.md",
    "docs/AUDIT_HANDOFF_2.0.1.md",
    "docs/AUDIT_HANDOFF_2.1.0.md",
    "docs/AUDITORIA-FINAL-CODEX.md",
    "docs/HOMOLOGACAO-2.1.0.md",
]

# Payload de cada componente: nome na árvore orig -> caminho real.
# Mesmo mapeamento de prepare-arch.py do projeto Arch.
def payload_map(vendor: Path) -> dict[str, dict[str, Path]]:
    res = vendor / "certisign" / "res"
    return {
        "advbr-safesign": {
            "NOTICE": ROOT / "NOTICE",
            "libaetpkss.so": vendor / "safesign" / "libaetpkss.so",
            "advbr-safesign.module": ROOT / "integrations" / "pkcs11" / "advbr-safesign.module",
        },
        "advbr-softplan": {
            "NOTICE": ROOT / "NOTICE",
            "websigner": vendor / "softplan" / "websigner",
            "component.json": ROOT / "integrations" / "components" / "websigner.json",
            "components.md": ROOT / "docs" / "components.md",
        },
        "advbr-certisign": {
            "NOTICE": ROOT / "NOTICE",
            "cswebsigner": vendor / "certisign" / "certisign",
            "component.json": ROOT / "integrations" / "components" / "certisign.json",
            "advbr-certisign": ROOT / "bin" / "advbr-certisign",
            "br.com.certisign.websigner.json": ROOT / "integrations" / "firefox" / "br.com.certisign.websigner.json",
            **{name: res / name for name in [
                "auth.glade", "cert.png", "dir_chooser.glade", "file_chooser.glade",
                "p12import.glade", "pin.glade", "set_password.glade", "successbox.glade",
            ]},
        },
        "advbr-native": {
            "NOTICE": ROOT / "NOTICE",
        },
    }


def fail(msg: str) -> None:
    raise SystemExit(f"prepare-debian: {msg}")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


FORBIDDEN_TRACKED = re.compile(
    r"^(vendor|components|pkg)/|\.(so(\.[0-9]+)*|dll|exe|msi|deb)$|\.orig\.tar\.[A-Za-z0-9]+$")


def check_no_forbidden_tracked() -> None:
    """Reprova payload proprietário ou artefato versionado por acidente.

    Defesa em profundidade: .gitignore não protege arquivo já tracked, e o
    tarball orig vem de git archive (só tracked). Padrões ancorados na raiz
    para não casar com integrations/components/*.json, que é fonte legítima.
    """
    result = subprocess.run(["git", "-C", str(ROOT), "ls-files"],
                            check=True, capture_output=True, text=True)
    bad = [line for line in result.stdout.splitlines() if FORBIDDEN_TRACKED.search(line)]
    if bad:
        fail("arquivos proibidos versionados (remova do Git antes de preparar):\n  "
             + "\n  ".join(bad))


def changelog_version(pkg: str) -> str:
    """Versão Debian completa (ex.: 2.1.0-1) a partir do debian/changelog."""
    first = (PACKAGING / pkg / "debian" / "changelog").read_text().splitlines()[0]
    match = re.match(r"^(\S+) \(([^)]+)\)", first)
    if not match or match.group(1) != pkg:
        fail(f"changelog inválido para {pkg}: {first!r}")
    return match.group(2)


def upstream_version(debian_version: str) -> str:
    return debian_version.rsplit("-", 1)[0] if "-" in debian_version else debian_version


def deterministic_tar_xz(tree: Path, prefix: str) -> bytes:
    """Tar+xz determinístico: metadados zerados, ordem fixa, donos 0.

    O hash depende do conteúdo E dos modos (permissões), não do instante nem
    do dono. Os SHA256SUMS dos componentes cobrem só o conteúdo: o modo é
    fixado na origem por stage-vendor.sh (755 binários, 644 demais).
    """
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for path in sorted(tree.rglob("*")):
            rel = path.relative_to(tree).as_posix()
            info = tarfile.TarInfo(f"{prefix}/{rel}")
            stat = path.lstat()
            info.mtime = 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            if path.is_dir():
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                tar.addfile(info)
            elif path.is_symlink():
                info.type = tarfile.SYMTYPE
                info.linkname = os.readlink(path)
                info.mode = 0o777
                tar.addfile(info)
            else:
                info.size = stat.st_size
                info.mode = stat.st_mode & 0o777
                with path.open("rb") as stream:
                    tar.addfile(info, stream)
    return lzma.compress(buffer.getvalue(), preset=9)


def extract_tar(tar: tarfile.TarFile, dest: Path) -> None:
    """Extrai com filtro `data` quando disponível (Python >= 3.12 ou backporte).

    No Python 3.11 sem o backporte do PEP 706 (ex.: Debian 12), valida os
    membros manualmente antes de extrair: nada de caminho absoluto, `..` ou
    links — as fontes aqui são o git archive do projeto e os payloads montados
    por este script.
    """
    try:
        tar.extractall(dest, filter="data")
        return
    except TypeError:
        pass
    for member in tar.getmembers():
        parts = Path(member.name).parts
        if member.name.startswith("/") or ".." in parts:
            fail(f"membro inseguro no tarball: {member.name}")
        if member.issym() or member.islnk():
            fail(f"link inesperado no tarball: {member.name}")
    tar.extractall(dest)


def extract_orig_xz(data: bytes, dest: Path) -> None:
    with tarfile.open(fileobj=io.BytesIO(lzma.decompress(data))) as tar:
        extract_tar(tar, dest)


def git_archive_tree(ref: str, dest: Path) -> None:
    """Extrai a árvore de `ref` em dest (git archive, como no script Arch)."""
    if ref == "HEAD" and subprocess.run(
        ["git", "-C", str(ROOT), "status", "--porcelain"],
        capture_output=True, text=True).stdout.strip():
        fail("há alterações não commitadas na árvore; o tarball orig deve ser "
             "gerado de um commit limpo. Commite as mudanças (ou use "
             "--ref <commit>) e rode de novo. vendor/ é gitignored e não "
             "afeta esta verificação.")
    result = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", ref],
        check=True, capture_output=True)
    with tarfile.open(fileobj=io.BytesIO(result.stdout)) as tar:
        extract_tar(tar, dest)


def source_version(tree: Path) -> str:
    init = (tree / "src" / "advbr_websigner" / "__init__.py").read_text()
    match = re.search(r'^__version__ = "([^"]+)"', init, re.M)
    if not match:
        fail("__version__ não encontrado em src/advbr_websigner/__init__.py")
    return match.group(1)


def build_main_orig(ref: str, work: Path) -> tuple[bytes, str, str]:
    """Gera o tarball orig do pacote principal. Devolve (bytes, versão, nome)."""
    tree = work / "tree"
    tree.mkdir()
    git_archive_tree(ref, tree)
    for rel in PRUNE:
        target = tree / rel
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
    version = source_version(tree)
    debian_version = changelog_version(MAIN_PKG)
    if upstream_version(debian_version) != version:
        fail(f"changelog Debian é {debian_version}, mas a fonte é {version}; "
             "atualize packaging/debian/advbr-websigner/debian/changelog")
    name = f"{MAIN_PKG}_{version}.orig.tar.xz"
    return deterministic_tar_xz(tree, f"{MAIN_PKG}-{version}"), version, name


def register_orig_hash(ref: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        data, version, name = build_main_orig(ref, Path(tmp))
    digest = hashlib.sha256(data).hexdigest()
    out = PACKAGING / MAIN_PKG / "orig.sha256"
    out.write_text(f"{digest}  {name}\n")
    print(f"{digest}  {name}")
    print(f"hash registrado em {out.relative_to(ROOT)}")
    print("revise as diferenças da fonte e commite este arquivo; a preparação")
    print("passa a falhar se o tarball orig mudar sem regravação do hash.")


def prepare_main(dest: Path, ref: str) -> Path:
    pin = PACKAGING / MAIN_PKG / "orig.sha256"
    if not pin.exists():
        fail(f"{pin.relative_to(ROOT)} ausente; rode primeiro:\n"
             "  python3 scripts/prepare-debian.py --register-orig-hash\n"
             "e commite o arquivo após revisar a fonte.")
    parts = pin.read_text().split()
    if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{64}", parts[0]):
        fail(f"{pin.relative_to(ROOT)} malformado; rode --register-orig-hash de novo")
    expected, pinned_name = parts
    with tempfile.TemporaryDirectory() as tmp:
        data, version, name = build_main_orig(ref, Path(tmp))
    if pinned_name != name:
        fail(f"orig.sha256 está pinado para {pinned_name}, mas a fonte gera {name}; "
             "rode --register-orig-hash após revisar a mudança de versão")
    digest = hashlib.sha256(data).hexdigest()
    if digest != expected:
        fail(f"SHA-256 do tarball orig diverge do pinado em orig.sha256:\n"
             f"  esperado: {expected}\n  atual:    {digest}\n"
             "Se a mudança de fonte foi intencional, revise e rode\n"
             "  python3 scripts/prepare-debian.py --register-orig-hash")
    (dest / name).write_bytes(data)
    tree = dest / f"{MAIN_PKG}-{version}"
    tree.mkdir()
    extract_orig_xz(data, tree)
    # O tarball tem prefixo <pkg>-<versao>/; a árvore de build é essa raiz.
    inner = tree / f"{MAIN_PKG}-{version}"
    for child in inner.iterdir():
        shutil.move(str(child), tree)
    inner.rmdir()
    shutil.copytree(PACKAGING / MAIN_PKG / "debian", tree / "debian")
    print(tree)
    return tree


def prepare_component(dest: Path, pkg: str, vendor: Path) -> Path:
    sums_file = PACKAGING / pkg / "SHA256SUMS"
    if not sums_file.exists():
        fail(f"{sums_file.relative_to(ROOT)} ausente")
    expected = {}
    for line in sums_file.read_text().splitlines():
        if line.strip():
            digest, name = line.split(None, 1)
            expected[name.strip()] = digest
    mapping = payload_map(vendor)[pkg]
    if set(mapping) != set(expected):
        fail(f"{pkg}: SHA256SUMS e mapeamento de payload divergem: "
             f"só no mapa={sorted(set(mapping) - set(expected))}, "
             f"só no SHA256SUMS={sorted(set(expected) - set(mapping))}")
    debian_version = changelog_version(pkg)
    version = upstream_version(debian_version)
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp) / "tree"
        tree.mkdir()
        for name, src in sorted(mapping.items()):
            if not src.exists():
                fail(f"{pkg}: arquivo ausente: {src} "
                     "(prepare o payload com scripts/stage-vendor.sh)")
            digest = sha256_file(src)
            if digest != expected[name]:
                fail(f"{pkg}: SHA-256 divergente: {name}\n"
                     f"  esperado: {expected[name]}\n  atual:    {digest}\n"
                     "Se o payload mudou intencionalmente, atualize "
                     f"packaging/debian/{pkg}/SHA256SUMS após revisar.")
            shutil.copyfile(src, tree / name)
            shutil.copymode(src, tree / name)
        data = deterministic_tar_xz(tree, f"{pkg}-{version}")
    name = f"{pkg}_{version}.orig.tar.xz"
    (dest / name).write_bytes(data)
    out = dest / f"{pkg}-{version}"
    out.mkdir()
    extract_orig_xz(data, out)
    inner = out / f"{pkg}-{version}"
    for child in inner.iterdir():
        shutil.move(str(child), out)
    inner.rmdir()
    shutil.copytree(PACKAGING / pkg / "debian", out / "debian")
    print(out)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path, nargs="?",
                        help="diretório de build (precisa estar vazio/inexistente)")
    parser.add_argument("--vendor", type=Path, default=ROOT / "vendor")
    parser.add_argument("--ref", default="HEAD", help="ref Git da fonte (padrão: HEAD)")
    parser.add_argument("--register-orig-hash", action="store_true",
                        help="regrava packaging/debian/advbr-websigner/orig.sha256 a partir de --ref")
    args = parser.parse_args()
    check_no_forbidden_tracked()

    if args.register_orig_hash:
        register_orig_hash(args.ref)
        return
    if args.dest is None:
        parser.error("informe o diretório de destino (ou use --register-orig-hash)")

    dest = args.dest.resolve()
    try:
        dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    except FileExistsError:
        fail(f"destino já existe: {dest} (use um diretório novo)")
    vendor = args.vendor.resolve()

    trees = [prepare_main(dest, args.ref)]
    for pkg in COMPONENT_PKGS:
        trees.append(prepare_component(dest, pkg, vendor))

    if shutil.which("dpkg-buildpackage") is None:
        print("\naviso: dpkg-buildpackage não encontrado neste sistema.", file=sys.stderr)
        print("As árvores foram preparadas; construá-as em uma máquina Debian/Ubuntu:", file=sys.stderr)
    print("\nConstrução (em Debian/Ubuntu, sem root):")
    for tree in trees:
        print(f"  cd {tree} && dpkg-buildpackage -us -uc -b")
    print("\nInstalação (os .deb saem no diretório pai de cada árvore):")
    print(f"  sudo apt install {dest}/advbr-websigner_*.deb {dest}/advbr-safesign_*.deb \\")
    print(f"    {dest}/advbr-softplan_*.deb {dest}/advbr-certisign_*.deb {dest}/advbr-native_*.deb")


if __name__ == "__main__":
    main()
