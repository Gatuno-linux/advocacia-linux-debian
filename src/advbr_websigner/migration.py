"""Migração reversível dos arquivos do SafeSign para o pacman (A5, 2.1.0).

O problema da 2.0.0: quatro caminhos do SafeSign existiam fora do pacman
(``pacman -Qo`` não reconhecia nenhum deles) e o rollback documentado não os
cobria. Aqui existe um plano explícito — e um plano que pode ser simulado.

O que esta máquina faz:

1. **Planeja** (somente leitura): para cada alvo, diz se existe, se é link, qual
   o sha256, se é dono de pacote e qual seria a ação.
2. **Aplica** (só com ``--apply`` e root): copia o alvo para um cofre privado
   (``0700``, arquivos ``0600``, modo original preservado), grava o manifesto do
   que mudou e remove o alvo **apenas** depois de o backup ser verificado pelo
   hash. Alvo de pacote é recusado.
3. **Reverte** (``--rollback``): devolve os arquivos do cofre ao lugar e confere
   o hash restaurado. Reverte **somente** o que o próprio plano mudou.

O cofre fica em ``/var/lib/advbr-migration/<identificador>/`` e o
manifesto em ``journal.json`` no mesmo diretório. Nada de PIN, certificado ou
conteúdo de documento é lido: o que se copia é biblioteca, ``.so`` e módulo de
configuração — e o hash é do arquivo inteiro, sem interpretá-lo.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
import stat
import tempfile
import subprocess
import fcntl
from contextlib import contextmanager
from pathlib import Path
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence


#: Caminhos que a 2.0.0 deixou fora do pacman. A ordem é a de leitura do problema.
TARGETS: Sequence[str] = (
    "/usr/lib/advbr/safesign/libaetpkss.so",
    "/usr/lib/libaetpkss.so",
    "/pkcs11/adv-br.so",
    "/etc/pkcs11/modules/advbr-safesign.module",
)

#: Raiz alternativa — existe **só** para a suíte de testes simular o sistema.
ROOT_ENV = "ADVBR_MIGRATION_ROOT"

#: Pacotes que passam a ser donos dos arquivos.
PACKAGES = ("advbr-safesign", "advbr-softplan", "advbr-certisign")

MIGRATION_SUBDIR = "migration"
JOURNAL_NAME = "journal.json"
BACKUP_DIRNAME = "backup"


class MigrationError(RuntimeError):
    """Migração recusada. A mensagem diz o motivo, nunca conteúdo de arquivo."""


@dataclass(frozen=True)
class Action:
    """Uma linha do plano."""

    path: str
    exists: bool
    action: str  # adotar | manter | ausente | recusar
    detail: str = ""
    sha256: Optional[str] = None
    owner: Optional[str] = None
    symlink: bool = False

    def as_dict(self) -> Dict[str, object]:
        return {
            "caminho": self.path,
            "existe": self.exists,
            "acao": self.action,
            "detalhe": self.detail,
            "sha256": self.sha256,
            "dono": self.owner,
            "symlink": self.symlink,
        }


def root_prefix() -> str:
    """Raiz onde a migração opera (``/`` em produção, ``/tmp/...`` em teste)."""
    root = os.environ.get(ROOT_ENV) or "/"
    if root != "/" and (os.geteuid() == 0 or not os.path.isabs(root) or os.path.realpath(root) != root):
        raise MigrationError("raiz de teste inválida")
    return root


def _real(target: str) -> str:
    if target not in TARGETS:
        raise MigrationError("destino fora do plano")
    path = os.path.join(root_prefix(), target.lstrip("/"))
    parent = os.path.dirname(path)
    if os.path.realpath(parent) != parent:
        raise MigrationError("diretório de destino indireto")
    return path


def sha256_file(path: str) -> Optional[str]:
    """sha256 do arquivo, ou ``None`` se não for arquivo regular legível."""
    try:
        if not os.path.isfile(path) or os.path.islink(path):
            return None
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        return digest.hexdigest()
    except OSError:
        return None


def pacman_owner(path: str) -> Optional[str]:
    """Pacote dono do caminho, segundo o ``pacman``. ``None`` = sem dono."""
    if root_prefix() != "/":
        return None
    try:
        result = subprocess.run(["/usr/bin/pacman", "-Qqo", "--", path],
                                capture_output=True, text=True, timeout=10,
                                env={"LC_ALL": "C", "PATH": "/usr/bin"})
    except (OSError, subprocess.SubprocessError) as exc:
        raise MigrationError("consulta ao pacman indisponível") from exc
    if result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip()
    if result.returncode == 1 and result.stderr.strip() == f"error: No package owns {path}":
        return None
    raise MigrationError("propriedade inconclusiva: " + path)


def plan(targets: Optional[Sequence[str]] = None) -> List[Action]:
    """Plano somente leitura: nenhum arquivo é criado, movido ou removido."""
    actions: List[Action] = []
    for target in targets if targets is not None else TARGETS:
        real = _real(target)
        if not (os.path.exists(real) or os.path.islink(real)):
            actions.append(Action(path=target, exists=False, action="ausente"))
            continue
        owner = pacman_owner(real)
        digest = sha256_file(real)
        symlink = os.path.islink(real)
        if owner is not None:
            actions.append(
                Action(
                    path=target,
                    exists=True,
                    action="manter",
                    detail=f"já pertence ao pacote {owner}",
                    sha256=digest,
                    owner=owner,
                    symlink=symlink,
                )
            )
        elif symlink:
            # Link não é seguido: o alvo é registrado como texto e recriado no
            # rollback. Um link para fora do sistema não vira cópia de conteúdo.
            actions.append(
                Action(
                    path=target,
                    exists=True,
                    action="adotar_link",
                    detail=f"link para {os.readlink(real)}; o pacote passa a ser dono",
                    sha256=None,
                    symlink=True,
                )
            )
        elif digest is None:
            actions.append(
                Action(
                    path=target,
                    exists=True,
                    action="recusar",
                    detail="não é arquivo regular legível",
                )
            )
        else:
            actions.append(
                Action(
                    path=target,
                    exists=True,
                    action="adotar",
                    detail="será copiado para o cofre e removido; o pacote instala a versão gerenciada",
                    sha256=digest,
                )
            )
    return actions


def _base():
    if root_prefix() == "/":
        return Path("/var/lib/advbr-migration")
    return Path(root_prefix()) / "state" / MIGRATION_SUBDIR


def _sync(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _private(directory):
    info = directory.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o077 or directory.resolve() != directory):
        raise MigrationError("cofre não é privado ou aponta a outro diretório")


@contextmanager
def _locked():
    if root_prefix() == "/" and os.geteuid() != 0:
        raise MigrationError("migração do sistema requer privilégios administrativos")
    base = _base()
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    _private(base)
    _sync(base.parent)
    fd = os.open(base, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if root_prefix() == "/" and Path("/var/lib/pacman/db.lck").exists():
            raise MigrationError("pacman ocupado")
        yield base
    finally:
        os.close(fd)


def _write_journal(directory, payload):
    dest = directory / JOURNAL_NAME
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as f:
        json.dump(payload, f, sort_keys=True, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, dest)
    _sync(directory)


def _matches(item, path):
    if item["tipo"] == "link":
        return os.path.islink(path) and os.readlink(path) == item["alvo"]
    return (not os.path.islink(path) and os.path.isfile(path)
            and stat.S_IMODE(os.stat(path).st_mode) == item["modo"]
            and sha256_file(path) == item["sha256"])


def _backup(directory, index):
    return directory / BACKUP_DIRNAME / str(index)


def _snapshot(directory, action):
    path = _real(action.path)
    info = os.lstat(path)
    if info.st_uid != os.geteuid() or info.st_gid != os.getegid():
        raise MigrationError("proprietário inesperado: " + path)
    if action.symlink:
        return dict(caminho=action.path, tipo="link", alvo=os.readlink(path))
    mode = stat.S_IMODE(info.st_mode)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or mode & 0o7022:
        raise MigrationError("arquivo ou modo inesperado: " + path)
    dest = _backup(directory, TARGETS.index(action.path))
    with open(path, "rb") as src, open(dest, "xb") as out:
        os.fchmod(out.fileno(), 0o600)
        shutil.copyfileobj(src, out)
        out.flush()
        os.fsync(out.fileno())
    if not action.sha256 or sha256_file(dest) != action.sha256:
        raise MigrationError("integridade da cópia não confirmada")
    return dict(caminho=action.path, tipo="arquivo", backup=str(dest),
                modo=mode, sha256=action.sha256)


def apply(actions=None, dry_run=True):
    actions = list(plan() if actions is None else actions)
    result = dict(modo="simulação", acoes=[a.as_dict() for a in actions], cofre=None)
    if dry_run:
        return result
    with _locked() as base:
        if actions != plan() or any(a.action == "recusar" for a in actions):
            raise MigrationError("plano mudou ou contém alvo recusado")
        selected = [a for a in actions if a.action in ("adotar", "adotar_link")]
        if not selected:
            return dict(result, modo="sem alterações")
        directory = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%dT%H%M%S-"), dir=base))
        (directory / BACKUP_DIRNAME).mkdir(mode=0o700)
        items = [_snapshot(directory, a) for a in selected]
        _sync(directory / BACKUP_DIRNAME)
        journal = dict(versao=2, raiz=root_prefix(), movidos=items, estado="preparado")
        _write_journal(directory, journal)
        _sync(base)
        try:
            for item in items:
                path = _real(item["caminho"])
                if pacman_owner(path) or not _matches(item, path):
                    raise MigrationError("destino alterado")
                os.unlink(path)
                _sync(os.path.dirname(path))
            journal["estado"] = "aplicado"
            _write_journal(directory, journal)
        except (OSError, MigrationError) as exc:
            raise MigrationError(f"migração interrompida, recupere pelo cofre {directory}") from exc
        return dict(result, modo="aplicado", cofre=str(directory))


def list_journals():
    base = _base()
    return sorted(str(p.parent) for p in base.glob("*/" + JOURNAL_NAME))


def _validate(directory, data):
    if (not isinstance(data, dict) or data.get("raiz") != root_prefix()
            or data.get("versao") != 2 or data.get("estado") not in ("preparado", "aplicado")
            or not isinstance(data.get("movidos"), list) or not data["movidos"]):
        raise MigrationError("registro inválido, já revertido ou de outra raiz")
    seen = set()
    for item in data["movidos"]:
        target = item.get("caminho") if isinstance(item, dict) else None
        path = _real(target)
        if any(p.exists() and not p.is_dir() for p in Path(path).parents):
            raise MigrationError("diretório de destino bloqueado")
        if target in seen or pacman_owner(path):
            raise MigrationError("alvo repetido ou gerenciado pelo pacman")
        seen.add(target)
        if item.get("tipo") == "arquivo":
            backup = _backup(directory, TARGETS.index(target))
            mode = item.get("modo")
            if (item.get("backup") != str(backup) or not isinstance(mode, int)
                    or not 0 <= mode <= 0o777 or mode & 0o022
                    or not item.get("sha256") or sha256_file(backup) != item["sha256"]):
                raise MigrationError("cópia ou modo inválido")
        elif item.get("tipo") != "link" or not isinstance(item.get("alvo"), str) or not item["alvo"]:
            raise MigrationError("registro de link inválido")
        if os.path.lexists(path) and not _matches(item, path):
            raise MigrationError("conflito: arquivo posterior preservado em " + path)


def _restore(item):
    path = _real(item["caminho"])
    parent = os.path.dirname(path)
    # O pacman remove diretórios vazios ao desinstalar os componentes.
    missing = []
    for ancestor in Path(path).parents:
        if ancestor.exists():
            break
        missing.append(ancestor)
    for folder in reversed(missing):
        folder.mkdir(mode=0o755)
        _sync(folder.parent)
    if os.path.lexists(path):
        if not _matches(item, path):
            raise MigrationError("destino mudou durante reversão")
        return
    if item["tipo"] == "link":
        os.symlink(item["alvo"], path)
    else:
        with tempfile.TemporaryDirectory(dir=parent) as staging:
            temp = Path(staging) / "restaurado"
            shutil.copy2(item["backup"], temp)
            os.chmod(temp, item["modo"])
            with temp.open("rb") as f:
                os.fsync(f.fileno())
            if not _matches(item, temp):
                raise MigrationError("falha na verificação antes de restaurar")
            os.link(temp, path)
    _sync(parent)


def rollback(directory=None):
    if not directory:
        raise MigrationError("informe --rollback=/caminho/do/cofre")
    with _locked() as base:
        chosen = Path(directory)
        if chosen.parent != base:
            raise MigrationError("cofre fora da raiz")
        _private(chosen)
        _private(chosen / BACKUP_DIRNAME)
        record = chosen / JOURNAL_NAME
        if record.is_symlink() or not record.is_file():
            raise MigrationError("registro indisponível")
        data = json.loads(record.read_text())
        _validate(chosen, data)
        for item in data["movidos"]:
            _restore(item)
        data["estado"] = "revertido"
        _write_journal(chosen, data)
        return dict(modo="revertido", cofre=str(chosen), restaurados=data["movidos"])
