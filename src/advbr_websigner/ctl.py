"""``advbrctl`` — diagnóstico local, somente leitura, sem dado pessoal.

Regras que o comando respeita por construção:

* **não pede PIN**, não abre interface, não fala com o token além do que o
  sistema já expõe (presença do dispositivo USB e do serviço PC/SC);
* **não revela** nome do titular, CPF, número de série, rótulo de token nem
  conteúdo de certificado: nenhuma chamada a ``p11-kit list-modules`` é feita
  justamente porque ela imprime os rótulos;
* **não altera** nada: nenhuma escrita, nenhum ``chmod``, nenhum ``enable``;
* mensagens em português brasileiro, com código de saída documentado.

Códigos de saída:

======  =====================================================================
0       tudo que foi verificado está certo
1       pelo menos um item reprovado
2       uso incorreto da linha de comando
3       verificação não aplicável neste ambiente (ex.: sem sessão gráfica)
======  =====================================================================
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from . import PROGRAM_NAME, __version__
from .backend import (
    SAFESIGN_LIBRARY_PATHS,
    COMPONENT_CERTISIGN,
    COMPONENT_WEBSIGNER,
    certisign_resource_dir,
    choose_backend,
    installed_components,
    pkcs11_module_path,
    resolve_component,
)
from .daemon import process_running
from . import migration
from .errors import AdvBrError, BackendNotConfigured
from .paths import (
    components_dir_candidates,
    config_home,
    find_components_dir,
    runtime_dir,
    admin_socket_path,
    socket_path,
)

EXIT_OK = 0
EXIT_PROBLEM = 1
EXIT_USAGE = 2
EXIT_NOT_APPLICABLE = 3

OK = "ok"
FAIL = "falha"
WARN = "aviso"
SKIP = "não aplicável"

#: Identificadores USB conhecidos dos leitores/tokens do público-alvo.
USB_DEVICES = {
    ("1059", "0017"): "GD StarSign CUT",
}

#: Manifestos de Native Messaging que o projeto instala.
MANIFESTS = {
    "br.com.softplan.webpki": "websigner@softplan_com_br",
    "br.com.certisign.websigner": "websigner@certisign.com.br",
}

#: Extensões compatíveis por manifesto (o Softplan aceita dois IDs).
MANIFEST_EXTENSIONS = {
    "br.com.softplan.webpki": (
        "websigner@softplan_com_br",
        "websigner@softplan.com.br",
    ),
    "br.com.certisign.websigner": (
        "websigner@certisign.com.br",
    ),
}

#: Biblioteca principal e links de compatibilidade do SafeSign.
SAFESIGN_MAIN = "/usr/lib/advbr/safesign/libaetpkss.so"
SAFESIGN_EXPECTED_SONAME = "libaetpkss.so.3"
SAFESIGN_LINKS = (
    "/usr/lib/libaetpkss.so",
    "/usr/lib/libaetpkss.so.3",
    "/pkcs11/adv-br.so",
)

#: Binários do host que o Firefox executa.
HOST_BINARIES = (
    "/usr/bin/advbr-websigner",
    "/usr/bin/advbr-certisign",
    "/usr/bin/advbrctl",
)


@dataclass
class Check:
    """Resultado de uma verificação individual."""

    name: str
    state: str
    detail: str = ""
    hint: str = ""

    def as_dict(self) -> Dict[str, str]:
        payload = {"verificacao": self.name, "estado": self.state}
        if self.detail:
            payload["detalhe"] = self.detail
        if self.hint:
            payload["sugestao"] = self.hint
        return payload


@dataclass
class Report:
    """Conjunto de verificações de um comando."""

    command: str
    checks: List[Check] = field(default_factory=list)

    def add(self, check: Check) -> None:
        self.checks.append(check)

    @property
    def state(self) -> str:
        if any(check.state == FAIL for check in self.checks):
            return "problema"
        if all(check.state in (OK, SKIP) for check in self.checks):
            return "ok" if any(check.state == OK for check in self.checks) else "nao_aplicavel"
        return "aviso"

    def exit_code(self) -> int:
        state = self.state
        if state == "problema":
            return EXIT_PROBLEM
        if state == "nao_aplicavel":
            return EXIT_NOT_APPLICABLE
        return EXIT_OK

    def as_dict(self) -> Dict[str, object]:
        return {
            "comando": self.command,
            "estado": self.state,
            "versao": __version__,
            "verificacoes": [check.as_dict() for check in self.checks],
        }

    def render(self) -> str:
        lines = [f"{PROGRAM_NAME} {__version__} — {self.command}", ""]
        for check in self.checks:
            marker = {OK: "[ ok ]", FAIL: "[FALHA]", WARN: "[aviso]", SKIP: "[ -- ]"}.get(
                check.state, "[?]"
            )
            lines.append(f"{marker} {check.name}" + (f": {check.detail}" if check.detail else ""))
            if check.hint:
                lines.append(f"        -> {check.hint}")
        lines.append("")
        lines.append(f"resultado: {self.state}")
        return "\n".join(lines)


# ----------------------------------------------------------------------
# Utilidades de inspeção (nenhuma executa binário de terceiro)
# ----------------------------------------------------------------------
def _run(args: Sequence[str], timeout: float = 5.0) -> Optional[subprocess.CompletedProcess]:
    try:
        return subprocess.run(
            list(args),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            text=True,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def elf_needed(path: str) -> List[str]:
    """Bibliotecas ``DT_NEEDED`` de um ELF, via ``readelf`` (sem executá-lo)."""
    result = _run(["readelf", "-d", path])
    if result is None or result.returncode != 0:
        return []
    return re.findall(r"\(NEEDED\).*\[(.+?)\]", result.stdout or "")


def host_libraries() -> Dict[str, str]:
    """Mapa ``soname -> caminho`` segundo ``ldconfig -p``."""
    result = _run(["ldconfig", "-p"])
    mapping: Dict[str, str] = {}
    if result is None or result.returncode != 0:
        return mapping
    for line in (result.stdout or "").splitlines():
        parts = line.split()
        if len(parts) >= 2 and "=>" in line:
            mapping[parts[0]] = parts[-1]
    return mapping


def missing_libraries(path: str, libraries: Optional[Dict[str, str]] = None) -> List[str]:
    """``DT_NEEDED`` que o sistema não resolve — sem executar o binário."""
    libraries = host_libraries() if libraries is None else libraries
    missing = []
    for soname in elf_needed(path):
        if soname.startswith("ld-linux") or soname in libraries:
            continue
        missing.append(soname)
    return missing


def elf_soname(path: str) -> Optional[str]:
    """``DT_SONAME`` declarado no ELF, via ``readelf`` (sem carregar o ELF)."""
    result = _run(["readelf", "-d", path])
    if result is None or result.returncode != 0:
        return None
    match = re.search(r"\(SONAME\).*\[(.+?)\]", result.stdout or "")
    return match.group(1) if match else None


def safesign_checks(
    main_path: str = SAFESIGN_MAIN,
    link_paths: Sequence[str] = SAFESIGN_LINKS,
    expected_soname: str = SAFESIGN_EXPECTED_SONAME,
    *,
    include_main: bool = True,
    include_soname: bool = True,
    include_deps: bool = True,
    include_links: bool = True,
) -> List[Check]:
    """Verifica biblioteca principal, SONAME, dependências e links do SafeSign.

    Cobre o defeito que deixava a lista de certificados vazia no Portal OAB:
    o ELF tem ``SONAME libaetpkss.so.3`` e a extensão Certisign procura esse
    nome; sem o link versionado a biblioteca existia, mas não era encontrada.
    """
    checks: List[Check] = []
    main_present = os.path.isfile(main_path)
    if include_main:
        if main_present:
            checks.append(Check("libaetpkss principal", OK, main_path))
        else:
            checks.append(
                Check(
                    "libaetpkss principal",
                    FAIL,
                    f"biblioteca principal ausente: {main_path}",
                    "instale o pacote advbr-safesign",
                )
            )
    if include_soname:
        if not main_present:
            checks.append(Check("libaetpkss SONAME", FAIL, "não verificável: biblioteca ausente"))
        else:
            actual = elf_soname(main_path)
            if actual == expected_soname:
                checks.append(Check("libaetpkss SONAME", OK, actual))
            elif actual:
                checks.append(
                    Check(
                        "libaetpkss SONAME",
                        FAIL,
                        f"inesperado: {actual} (esperado {expected_soname})",
                        "use o SafeSign empacotado com o SONAME esperado pelo Certisign",
                    )
                )
            else:
                checks.append(
                    Check(
                        "libaetpkss SONAME",
                        FAIL,
                        "SONAME ausente",
                        "o ELF preservado precisa declarar o SONAME usado pela extensão Certisign",
                    )
                )
    if include_deps:
        if not main_present:
            checks.append(Check("libaetpkss dependências ELF", FAIL, "biblioteca ausente"))
        else:
            missing = missing_libraries(main_path)
            if missing:
                checks.append(
                    Check(
                        "libaetpkss dependências ELF",
                        FAIL,
                        ", ".join(missing),
                        "instale as bibliotecas que fornecem os DT_NEEDED",
                    )
                )
            else:
                checks.append(Check("libaetpkss dependências ELF", OK, "dependências resolvidas"))
    if include_links:
        issues: List[str] = []
        valid = 0
        for link in link_paths:
            if not os.path.lexists(link):
                issues.append(f"{link}: ausente")
                continue
            if os.path.islink(link) and not os.path.exists(link):
                issues.append(f"{link}: link quebrado")
                continue
            if not os.path.exists(link):
                issues.append(f"{link}: ausente")
                continue
            same = False
            if main_present:
                try:
                    same = os.path.samefile(main_path, link)
                except OSError:
                    same = False
            if same:
                valid += 1
            else:
                issues.append(
                    f"{link}: aponta para outro driver ({os.path.realpath(link)})"
                )
        name = "links do SafeSign" if include_soname else "libaetpkss links"
        if issues:
            checks.append(
                Check(
                    name,
                    FAIL,
                    "; ".join(issues),
                    "os links devem existir e apontar para a mesma biblioteca principal",
                )
            )
        else:
            checks.append(
                Check(
                    name,
                    OK,
                    f"{valid}/{len(link_paths)} links apontam para a mesma biblioteca",
                )
            )
    return checks


def usb_devices() -> List[str]:
    """Nomes dos dispositivos USB conhecidos presentes (sem serial)."""
    found: List[str] = []
    base = "/sys/bus/usb/devices"
    try:
        entries = os.listdir(base)
    except OSError:
        return found
    for entry in entries:
        vendor_file = os.path.join(base, entry, "idVendor")
        product_file = os.path.join(base, entry, "idProduct")
        try:
            with open(vendor_file, "r", encoding="utf-8") as handle:
                vendor = handle.read().strip().lower()
            with open(product_file, "r", encoding="utf-8") as handle:
                product = handle.read().strip().lower()
        except OSError:
            continue
        name = USB_DEVICES.get((vendor, product))
        if name:
            found.append(name)
    return sorted(set(found))


def service_active(unit: str) -> Optional[bool]:
    binary = shutil.which("systemctl")
    if not binary:
        return None
    result = _run([binary, "is-active", unit])
    if result is None:
        return None
    return (result.stdout or "").strip() == "active"


#: Componente alvo das consultas (``websigner`` por padrão).
_COMPONENT = {"name": "websigner"}

#: Modo da migração: ``plan`` (padrão, somente leitura), ``apply`` ou ``rollback``.
_MIGRATE = {"mode": "plan", "journal": ""}


def daemon_status(timeout: float = 3.0) -> Optional[Dict[str, object]]:
    """Pergunta o estado ao daemon por controle local (nunca toca no token)."""
    import socket

    from .channel import read_frame_fd, write_frame_fd
    from .framing import HEADER_SIZE  # noqa: F401  (documenta o quadro)

    path = admin_socket_path(_COMPONENT["name"])
    if not os.path.exists(path):
        return None
    try:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect(path)
    except OSError:
        return None
    try:
        payload = json.dumps({"advbr_ctl": "status"}).encode("utf-8")
        write_frame_fd(sock.fileno(), payload)
        raw = read_frame_fd(sock.fileno(), timeout)
        return json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, AdvBrError):
        return None
    finally:
        try:
            sock.close()
        except OSError:
            pass


def runtime_permissions() -> List[Check]:
    """Confere dono e modo do runtime, do socket e da trava."""
    checks: List[Check] = []
    path = runtime_dir()
    try:
        info = os.lstat(path)
        mode = info.st_mode & 0o777
        if info.st_uid != os.geteuid():
            checks.append(Check("runtime", FAIL, f"{path} pertence a outro usuário"))
        elif mode & 0o077:
            checks.append(
                Check(
                    "runtime",
                    FAIL,
                    f"{path} com modo {oct(mode)}",
                    "execute advbrctl doctor novamente após reiniciar a sessão",
                )
            )
        else:
            checks.append(Check("runtime", OK, f"{path} modo {oct(mode)}"))
    except FileNotFoundError:
        checks.append(Check("runtime", OK, f"{path} ainda não existe (daemon parado)"))
    except OSError as error:
        checks.append(Check("runtime", FAIL, f"erro ao inspecionar {path}: {error.strerror}"))

    sock = admin_socket_path(_COMPONENT["name"])
    try:
        info = os.lstat(sock)
        mode = info.st_mode & 0o777
        if mode & 0o077:
            checks.append(Check("socket", FAIL, f"{sock} com modo {oct(mode)} (esperado 0600)"))
        elif info.st_uid != os.geteuid():
            checks.append(Check("socket", FAIL, f"{sock} pertence a outro usuário"))
        else:
            checks.append(Check("socket", OK, f"{sock} modo {oct(mode)}"))
    except FileNotFoundError:
        checks.append(Check("socket", OK, "socket ausente (daemon parado)"))
    except OSError as error:
        checks.append(Check("socket", FAIL, f"erro ao inspecionar {sock}: {error.strerror}"))
    return checks


# ----------------------------------------------------------------------
# Comandos
# ----------------------------------------------------------------------
def cmd_version(report: Report) -> None:
    report.add(Check("versao", OK, f"{__version__}"))
    report.add(Check("python", OK, sys.version.split()[0]))
    report.add(Check("executavel", OK, os.path.realpath(sys.argv[0]) or "-"))


def cmd_status(report: Report, json_mode: bool = False) -> int:
    info = daemon_status()
    if info is None:
        if json_mode:
            print(json.dumps({"daemon": "parado", "versao": __version__}, ensure_ascii=False))
        else:
            print(f"{PROGRAM_NAME} {__version__}: daemon parado")
        return EXIT_OK
    if json_mode:
        print(json.dumps(info, ensure_ascii=False, sort_keys=True, indent=2))
        return EXIT_OK
    print(f"{PROGRAM_NAME} {info.get('versao')}: daemon ativo (pid {info.get('pid')})")
    print(f"  tempo de vida: {info.get('uptime_s')}s   ocioso: {info.get('ocioso_s')}s")
    print(f"  clientes: {info.get('clientes')}")
    print(f"  display: {info.get('display') or '-'}   compositor: {info.get('compositor')}")
    print(f"  assinador com UI: {info.get('backend_ui') or 'parado'}")
    print(f"  assinador sem UI: {info.get('backend_sem_ui') or 'parado'}")
    print(f"  threads: {info.get('threads')}   fds: {info.get('fds')}   rss: {info.get('rss_kb')} kB")
    return EXIT_OK


def cmd_check_pcsc(report: Report) -> None:
    active = service_active("pcscd.socket")
    if active is None:
        report.add(Check("pcscd.socket", WARN, "systemctl indisponível para consultar"))
    elif active:
        report.add(Check("pcscd.socket", OK, "ativo"))
    else:
        report.add(
            Check(
                "pcscd.socket",
                FAIL,
                "inativo",
                "systemctl --user enable --now pcscd.socket não existe; use "
                "'sudo systemctl enable --now pcscd.socket' (unidade de sistema)",
            )
        )
    if shutil.which("pcscd") or os.path.exists("/usr/lib/pcsc/drivers"):
        report.add(Check("ccid", OK, "driver PC/SC presente em /usr/lib/pcsc/drivers"))
    else:
        report.add(
            Check("ccid", FAIL, "sem /usr/lib/pcsc/drivers", "instale o pacote ccid")
        )
    devices = usb_devices()
    if devices:
        report.add(Check("token", OK, ", ".join(devices)))
    else:
        report.add(
            Check(
                "token",
                WARN,
                "nenhum token conhecido conectado",
                "o assinador abre mesmo sem token; conecte o StarSign CUT para assinar",
            )
        )


def cmd_check_pkcs11(report: Report) -> None:
    """Confere o p11-kit pelo que está **configurado de verdade** (M2).

    Antes: duplicidade agrupada por nome de arquivo (dois nomes para a mesma
    biblioteca passavam), isolamento do Brave aprovado se *qualquer* módulo
    citasse a palavra, e dependências conferidas na biblioteca do AdvBr em vez
    da configurada no módulo. Agora cada módulo é resolvido individualmente.
    """
    from . import pkcs11 as p11

    modules = p11.scan()
    if modules:
        report.add(
            Check(
                "modulos p11-kit",
                OK,
                f"{len(modules)} definição(ões): "
                + ", ".join(f"{m.name} ({m.source})" for m in modules),
            )
        )
    else:
        report.add(
            Check(
                "modulos p11-kit",
                WARN,
                "nenhum .module encontrado",
                "instale integrations/pkcs11/ ou o pacote advbr-safesign",
            )
        )

    disabled = [m.name for m in modules if m.disabled]
    if disabled:
        report.add(Check("módulos desligados", OK, ", ".join(sorted(disabled))))

    active_modules = p11.active(modules)
    repeated = p11.duplicates(modules)
    if repeated:
        detail = "; ".join(
            f"{' | '.join(sorted(paths))}" for paths in repeated.values()
        )
        report.add(
            Check(
                "duplicidade de módulos",
                FAIL,
                detail,
                "dois registros de módulo ativos apontam para o mesmo driver; "
                "links extras para o mesmo inode não contam como duplicidade — "
                "mantenha um único .module ativo",
            )
        )
    else:
        identities = {
            module.identity() for module in active_modules
            if module.identity() is not None
        }
        report.add(
            Check(
                "duplicidade de módulos",
                OK,
                f"nenhum driver repetido ({len(active_modules)} registro(s) ativo(s), "
                f"{len(identities)} identidade(s) real(is))",
            )
        )

    brave = p11.brave_report(modules)
    state = str(brave["estado"])
    if state == "ok":
        report.add(
            Check(
                "isolamento do Brave (configuração)",
                OK,
                f"{brave['verificados']} módulo(s) ativo(s) proíbem brave, "
                "brave-browser e brave-origin na configuração",
            )
        )
        report.add(
            Check(
                "isolamento efetivo do Brave",
                WARN,
                "não observado: apenas a configuração dos módulos foi validada",
                "execute o Brave e confira os módulos mapeados no processo; "
                "a configuração sozinha não é prova de carga efetiva",
            )
        )
    elif state == "incompleto":
        report.add(
            Check(
                "isolamento do Brave (configuração)",
                FAIL,
                "; ".join(brave["problemas"]),  # type: ignore[arg-type]
                "todo módulo ativo precisa de disable-in com os três nomes",
            )
        )
    else:
        report.add(
            Check(
                "isolamento do Brave (configuração)",
                WARN,
                "nenhum módulo ativo a avaliar",
            )
        )

    # Biblioteca realmente configurada (não a "mais provável").
    configured = [m for m in modules if m.library_real() and not m.disabled]
    for module in configured:
        real = module.library_real()
        assert real is not None
        missing = missing_libraries(real)
        if missing:
            report.add(
                Check(
                    f"libaetpkss ({module.name})",
                    FAIL,
                    f"{real}: {', '.join(missing)}",
                    "instale o pacote que fornece a biblioteca (gdbm, openssl, pcsclite)",
                )
            )
        else:
            report.add(
                Check(
                    f"libaetpkss ({module.name})",
                    OK,
                    f"{real}: dependências resolvidas",
                )
            )

    broken = [m.name for m in modules if not m.disabled and m.identity() is None]
    if broken:
        report.add(
            Check(
                "módulo sem biblioteca",
                FAIL,
                ", ".join(broken),
                "o arquivo configurado em module: não existe ou é inválido",
            )
        )

    # Onde o SafeSign está instalado hoje (nativo do pacote vs dados do AdvBr).
    if os.path.isfile(SAFESIGN_MAIN):
        report.add(Check("SafeSign nativo", OK, SAFESIGN_MAIN))
    else:
        report.add(
            Check(
                "SafeSign nativo",
                WARN,
                f"biblioteca principal ausente: {SAFESIGN_MAIN}",
                "instale o pacote advbr-safesign",
            )
        )
    # Links de compatibilidade e SONAME: múltiplos links para o mesmo inode
    # não são módulos duplicados, mas um link ausente/quebrado impede o
    # Certisign de encontrar a biblioteca pelo SONAME.
    report.checks.extend(
        safesign_checks(
            include_main=False,
            include_soname=False,
            include_deps=False,
            include_links=True,
        )
    )
    components = find_components_dir()
    module = pkcs11_module_path(components)
    if module:
        report.add(Check("libaetpkss", OK, module))
    else:
        report.add(
            Check(
                "libaetpkss",
                WARN,
                "SafeSign não encontrado",
                "instale o componente SafeSign (pacote ou aplicativo do AdvBr)",
            )
        )
    if os.path.isfile(SAFESIGN_MAIN):
        for configured_module in configured:
            real = configured_module.library_real()
            if real is None:
                continue
            try:
                same = os.path.samefile(real, SAFESIGN_MAIN)
            except OSError:
                same = False
            if not same:
                report.add(
                    Check(
                        f"biblioteca configurada em {configured_module.name}",
                        WARN,
                        f"{real} difere da biblioteca nativa {SAFESIGN_MAIN}",
                        "confirme no módulo qual driver o p11-kit deve carregar",
                    )
                )


def manifest_dirs() -> List[str]:
    """Diretórios onde o Firefox procura manifestos de Native Messaging.

    Segue a ordem de precedência do Firefox no Linux: usuário
    (``~/.mozilla/native-messaging-hosts`` e
    ``$XDG_CONFIG_HOME/mozilla/native-messaging-hosts``) e depois sistema
    (``/usr/lib/mozilla/native-messaging-hosts`` e
    ``/usr/lib64/mozilla/native-messaging-hosts``).
    """
    from . import firefox

    return firefox.manifest_dirs()


def find_manifest(name: str) -> Optional[str]:
    from . import firefox

    paths = firefox.installed_manifests(name)
    return paths[0] if paths else None


def manifest_checks(
    directories: Optional[Sequence[str]] = None,
) -> List[Check]:
    """Verificações de manifesto instalado x efetivamente selecionado."""
    from . import firefox

    checks: List[Check] = []
    dirs = list(directories) if directories is not None else None
    for name, expected_target in firefox.MANIFEST_PROGRAMS.items():
        info = firefox.inspect_manifest(name, dirs)
        installed = list(info["installed"])
        effective = info["effective"]
        shadowed = list(info["shadowed"])
        if not installed:
            checks.append(
                Check(
                    f"manifesto {name} (instalado)",
                    FAIL,
                    "ausente em " + " e ".join(dirs or manifest_dirs()),
                    "instale integrations/firefox/ (reapply.sh faz isso)",
                )
            )
            checks.append(
                Check(f"manifesto {name} (efetivo)", FAIL, "nenhum manifesto instalado")
            )
            continue
        installed_detail = "; ".join(
            f"{firefox.manifest_source(path)}: {path}" for path in installed
        )
        checks.append(Check(f"manifesto {name} (instalado)", OK, installed_detail))
        if not isinstance(effective, dict):
            checks.append(Check(f"manifesto {name} (efetivo)", FAIL, "manifesto ilegível"))
            continue
        if not effective.get("valid_json"):
            checks.append(
                Check(
                    f"manifesto {name} (efetivo)",
                    FAIL,
                    str(effective.get("error") or "JSON inválido"),
                    "corrija ou remova o manifesto de maior precedência",
                )
            )
            continue
        data = effective["data"]
        assert isinstance(data, dict)
        target = str(effective["target"])
        allowed = list(effective["allowed"])  # type: ignore[arg-type]
        shadow_note = ""
        if shadowed:
            shadow_note = (
                f"; sombreia {len(shadowed)} manifesto(s): "
                + ", ".join(f"{firefox.manifest_source(path)} {path}" for path in shadowed)
            )
        origin = str(effective["source"])
        where = f"{origin}: {effective['path']} -> {target}{shadow_note}"
        if data.get("name") != name:
            checks.append(
                Check(
                    f"manifesto {name} (efetivo)",
                    FAIL,
                    f"campo 'name' diferente do arquivo ({where})",
                )
            )
        elif not os.path.isfile(target) or not os.access(target, os.X_OK):
            checks.append(
                Check(
                    f"manifesto {name} (efetivo)",
                    FAIL,
                    f"caminho inexistente: {target}{shadow_note}",
                )
            )
        elif target != expected_target or data.get("type") != "stdio":
            checks.append(
                Check(
                    f"manifesto {name} (efetivo)",
                    FAIL,
                    f"destino efetivo inesperado: {where}",
                    "o manifesto de maior precedência precisa apontar para o lançador nativo",
                )
            )
        elif (
            not isinstance(data.get("allowed_extensions"), list)
            or sorted(map(str, allowed))
            != sorted(firefox.MANIFEST_EXTENSIONS[name])
        ):
            checks.append(
                Check(
                    f"manifesto {name} (efetivo)",
                    FAIL,
                    f"extensões divergentes ({where})",
                )
            )
        else:
            checks.append(
                Check(
                    f"manifesto {name} (efetivo)",
                    OK,
                    f"{len(allowed)} extensão(ões), alvo {target}; {where}",
                )
            )
    return checks


def extension_checks(
    profiles: Optional[Sequence[Dict[str, str]]] = None,
) -> List[Check]:
    """Verifica extensão WebSigner instalada/ativa nos perfis identificados."""
    from . import firefox

    checks: List[Check] = []
    for name, extension_ids in firefox.MANIFEST_EXTENSIONS.items():
        status = firefox.extension_status(extension_ids, profiles)
        state = str(status["state"])
        if state == "ativa":
            active_ids = list(status["active"])
            details = []
            per = status["per_extension"]
            assert isinstance(per, dict)
            for ext_id in active_ids:
                info = per[ext_id]
                for profile_name, profile_info in (info.get("profiles") or {}).items():
                    if profile_info.get("state") == "ativa":
                        version = profile_info.get("version") or "versão não informada"
                        details.append(f"{ext_id} {version} no perfil {profile_name}")
            checks.append(
                Check(
                    f"extensão {name}",
                    OK,
                    "compatível instalada e ativa: " + "; ".join(details),
                )
            )
        elif state == "desativada":
            checks.append(
                Check(
                    f"extensão {name}",
                    FAIL,
                    "extensão compatível instalada mas desativada no perfil",
                    "habilite a extensão WebSigner no Firefox",
                )
            )
        elif state == "ausente":
            checks.append(
                Check(
                    f"extensão {name}",
                    FAIL,
                    "extensão compatível ausente nos perfis identificados",
                    "instale a extensão WebSigner correspondente no Firefox",
                )
            )
        else:
            checks.append(
                Check(
                    f"extensão {name}",
                    WARN,
                    "situação desconhecida: perfil do Firefox não identificado "
                    "ou extensions.json indisponível",
                    "o diagnóstico não afirmou presença nem ausência da extensão",
                )
            )
    return checks


def browser_checks(
    directories: Optional[Sequence[str]] = None,
    profiles: Optional[Sequence[Dict[str, str]]] = None,
) -> List[Check]:
    return manifest_checks(directories) + extension_checks(profiles)


def cmd_check_browser(report: Report) -> None:
    for check in browser_checks():
        report.add(check)
    if process_running("firefox"):
        report.add(Check("firefox", OK, "em execução"))
    else:
        report.add(Check("firefox", WARN, "não está em execução", "o daemon encerra sem ele"))


def cmd_check_signer(report: Report) -> None:
    components = find_components_dir()
    if components is None:
        report.add(
            Check(
                "componentes",
                FAIL,
                "diretório não encontrado",
                "candidatos: " + ", ".join(components_dir_candidates()),
            )
        )
        return
    report.add(Check("componentes", OK, components))
    installed = installed_components(components)
    for key, present in installed.items():
        if present:
            report.add(Check(f"componente {key}", OK, "instalado"))
        else:
            report.add(Check(f"componente {key}", WARN, "não instalado"))

    for key in (COMPONENT_WEBSIGNER, COMPONENT_CERTISIGN):
        if not installed.get(key):
            continue
        component = resolve_component(components, key)
        if component is None:
            continue
        missing = missing_libraries(component.binary)
        if missing:
            report.add(
                Check(f"dependências de {key}", FAIL, ", ".join(missing), "instale as bibliotecas")
            )
        else:
            report.add(Check(f"dependências de {key}", OK, "todas resolvidas"))

    for key in (COMPONENT_WEBSIGNER, COMPONENT_CERTISIGN):
        try:
            selected = choose_backend(None, components, key)
            report.add(Check(f"backend {key}", OK, selected.describe()))
        except BackendNotConfigured as error:
            report.add(Check(f"backend {key}", FAIL, str(error)))


def cmd_check_deps(report: Report) -> None:
    tools = {
        "python3": sys.executable,
        "Xwayland": shutil.which("Xwayland"),
        "xauth": shutil.which("xauth"),
        "readelf": shutil.which("readelf"),
        "umbriel": shutil.which("umbriel"),
    }
    for name, path in tools.items():
        if path:
            report.add(Check(f"ferramenta {name}", OK, path))
        elif name in ("xauth", "umbriel"):
            report.add(
                Check(
                    f"ferramenta {name}",
                    WARN,
                    "ausente",
                    "opcional: sem ele o Xauthority é escrito direto e a janela "
                    "segue só a regra do compositor",
                )
            )
        else:
            report.add(Check(f"ferramenta {name}", FAIL, "ausente", f"instale {name}"))
    library = shutil.which("Xwayland")
    if library is None:
        report.add(Check("sessão gráfica", SKIP, "Xwayland ausente"))



def cmd_check_native(report: Report) -> None:
    """Prontidão nativa, componente a componente (2.1.0).

    Separa o que costuma ser confundido: *está instalado nativamente* e *foi
    verificado em execução*. O diagnóstico não promove "instalado" a
    "funcionando" — isso exigiria PIN e o usuário.
    """
    from .backend import NativeBackend
    from . import components as components_module

    for binary in HOST_BINARIES:
        if os.path.isfile(binary) and os.access(binary, os.X_OK):
            report.add(Check(f"host: {os.path.basename(binary)}", OK, binary))
        else:
            report.add(
                Check(
                    f"host: {os.path.basename(binary)}",
                    FAIL,
                    f"ausente ou sem permissão de execução: {binary}",
                    "instale o pacote que fornece o lançador",
                )
            )

    native = True
    components_dir = find_components_dir()
    for key in (COMPONENT_WEBSIGNER, COMPONENT_CERTISIGN):
        component = resolve_component(components_dir, key)
        if component is None:
            native = False
            report.add(Check(f"nativo: {key}", FAIL, f"componente nativo ausente: {key}"))
            continue
        spec = component.spec
        if spec is not None and getattr(spec, "manifest", None):
            report.add(Check(f"manifesto componente: {key}", OK, str(spec.manifest)))
        else:
            report.add(
                Check(
                    f"manifesto componente: {key}",
                    WARN,
                    "componente encontrado pelo layout legado sem component.json",
                    "o pacote nativo instala component.json",
                )
            )
        if key == COMPONENT_CERTISIGN:
            spec_resources = getattr(spec, "resources", None)
            if components_module.resources_valid(spec_resources):
                report.add(
                    Check(f"recursos: {key}", OK, f"8 recursos íntegros em {spec_resources}")
                )
            else:
                report.add(
                    Check(
                        f"recursos: {key}",
                        FAIL,
                        f"recursos ausentes ou com hash divergente em {spec_resources}",
                        "reinstale o pacote advbr-certisign",
                    )
                )
        else:
            report.add(Check(f"recursos: {key}", OK, "componente sem recursos externos declarados"))
        missing = missing_libraries(component.binary)
        if missing:
            report.add(
                Check(
                    f"dependências ELF: {key}",
                    FAIL,
                    ", ".join(missing),
                    "instale as bibliotecas que faltam",
                )
            )
        else:
            report.add(Check(f"dependências ELF: {key}", OK, "dependências resolvidas"))
        try:
            selected = choose_backend(None, components_dir, key)
            if not isinstance(selected, NativeBackend):
                raise BackendNotConfigured("backend nativo não selecionado")
            report.add(Check(f"nativo: {key}", OK, selected.describe()))
        except BackendNotConfigured as exc:
            native = False
            report.add(Check(f"nativo: {key}", FAIL, str(exc)))

    present = os.path.isfile(SAFESIGN_MAIN)
    report.add(Check("nativo: safesign", OK if present else FAIL, SAFESIGN_MAIN))
    for check in safesign_checks():
        report.add(check)
    cmd_check_browser(report)
    ready = native and present and all(c.state != FAIL for c in report.checks)
    report.add(Check("dependência externa", OK if ready else FAIL,
                     "nenhum backend externo necessário" if ready else "independência não comprovada"))
    report.add(
        Check(
            "integração funcional",
            SKIP,
            "NÃO VERIFICADO: componente instalado e backend disponível não provam "
            "autenticação/assinatura; requer operação real com o usuário",
        )
    )
    report.add(Check("teste físico", SKIP, "autenticação e assinatura exigem o usuário"))


def cmd_check_packages(report: Report) -> None:
    """Quem é dono dos arquivos: pacote, usuário ou ninguém."""
    from . import migration

    pacotes = {
        "advbr-websigner": None,
        "advbr-safesign": None,
        "advbr-softplan": None,
        "advbr-certisign": None,
        "advbr-native": None,
    }
    inconclusivos = []
    for nome in pacotes:
        done = _run(["pacman", "-Q", nome])
        if done is None or done.returncode not in (0, 1):
            inconclusivos.append(nome)
            continue
        if done.returncode == 0 and done.stdout.strip():
            pacotes[nome] = done.stdout.strip()
    if inconclusivos:
        report.add(
            Check(
                "consulta pacman",
                FAIL,
                "inconclusiva para: " + ", ".join(sorted(inconclusivos)),
                "verifique se o banco do pacman está acessível",
            )
        )
    instalados = {k: v for k, v in pacotes.items() if v}
    required = set(pacotes) - {"advbr-native"} - set(inconclusivos)
    missing = required - set(instalados)
    if missing:
        report.add(Check("pacotes obrigatórios", FAIL, ", ".join(sorted(missing))))
    if instalados:
        report.add(
            Check(
                "pacotes advbr",
                OK,
                ", ".join(f"{k} {v.split()[-1]}" for k, v in sorted(instalados.items())),
            )
        )
    elif not inconclusivos:
        report.add(
            Check(
                "pacotes advbr",
                WARN,
                "nenhum pacote advbr-* instalado",
                "instale advbr-websigner e, se quiser o caminho nativo, os pacotes de componente",
            )
        )

    orfaos = []
    for action in migration.plan():
        if not action.exists:
            report.add(Check(action.path, FAIL, "arquivo obrigatório ausente"))
            continue
        if action.owner is None:
            orfaos.append(action.path)
        elif action.owner != "advbr-safesign":
            report.add(Check(action.path, FAIL, "proprietário inesperado"))
        elif action.action == "manter":
            report.add(
                Check(
                    f"dono: {action.path}",
                    OK,
                    f"pacote {action.owner}",
                )
            )
    soname_link = "/usr/lib/libaetpkss.so.3"
    if os.path.lexists(soname_link):
        done = _run(["pacman", "-Qqo", "--", soname_link])
        if done is not None and done.returncode == 0 and done.stdout.strip() == "advbr-safesign":
            report.add(Check(f"dono: {soname_link}", OK, "pacote advbr-safesign"))
        else:
            report.add(
                Check(
                    f"dono: {soname_link}",
                    FAIL,
                    "arquivo não pertence ao pacote advbr-safesign ou consulta inconclusiva",
                )
            )
    else:
        report.add(
            Check(
                f"dono: {soname_link}",
                FAIL,
                "link SONAME ausente",
                "atualize o pacote advbr-safesign para a revisão com libaetpkss.so.3",
            )
        )
    if orfaos:
        report.add(
            Check(
                "arquivos sem dono",
                FAIL,
                ", ".join(orfaos),
                "migre com: advbrctl migrate (simulação) e depois --apply com sudo",
            )
        )
    else:
        report.add(Check("arquivos sem dono", OK, "nenhum arquivo do SafeSign fora do pacman"))


def cmd_check_isolation(report: Report) -> None:
    """Isolamento do Brave isolado do resto do diagnóstico (M2)."""
    from . import pkcs11 as p11

    modules = p11.scan()
    brave = p11.brave_report(modules)
    state = str(brave["estado"])
    if state == "ok":
        report.add(
            Check(
                "isolamento do Brave (configuração)",
                OK,
                f"{brave['verificados']} módulo(s) ativo(s) com disable-in brave, "
                "brave-browser e brave-origin na configuração",
            )
        )
        report.add(
            Check(
                "isolamento efetivo do Brave",
                WARN,
                "não observado: apenas a configuração dos módulos foi validada",
                "a ausência de carga no processo do Brave exige observação real "
                "(módulos mapeados em /proc/<pid>/maps) sem autenticar pelo navegador",
            )
        )
    elif state == "incompleto":
        report.add(
            Check(
                "isolamento do Brave (configuração)",
                FAIL,
                "; ".join(brave["problemas"]),  # type: ignore[arg-type]
                "todo módulo ativo precisa dos três nomes em disable-in",
            )
        )
    else:
        report.add(
            Check(
                "isolamento do Brave (configuração)",
                WARN,
                "nenhum módulo ativo a avaliar",
            )
        )


def cmd_migrate(report: Report) -> None:
    """Plano, aplicação e reversão da migração do SafeSign (A5)."""
    from . import migration

    mode = _MIGRATE["mode"]
    try:
        if mode == "rollback":
            result = migration.rollback(_MIGRATE["journal"] or None)
            report.add(Check("rollback", OK, f"restaurado de {result['cofre']}"))
            for item in result["restaurados"]:  # type: ignore[index]
                report.add(Check(f"restaurado: {item['caminho']}", OK, "hash confere"))
            return
        actions = migration.plan()
        result = migration.apply(actions, dry_run=(mode == "plan"))
    except (migration.MigrationError, OSError, ValueError) as error:
        report.add(Check("migração", FAIL, str(error)))
        return

    for action in actions:
        state = OK if action.action in ("adotar", "adotar_link", "manter") else (SKIP if action.action == "ausente" else WARN)
        report.add(Check(f"{action.action}: {action.path}", state, action.detail))
    if mode == "plan":
        report.add(
            Check(
                "modo",
                OK,
                "simulação (nada foi escrito)",
                "para aplicar: sudo advbrctl migrate --apply",
            )
        )
        report.add(
            Check(
                "próximo passo",
                OK,
                "sudo pacman -U advbr-safesign-*.pkg.tar.zst advbr-softplan-*.pkg.tar.zst "
                "advbr-certisign-*.pkg.tar.zst",
            )
        )
    elif result["cofre"]:
        report.add(Check("cofre", OK, str(result["cofre"])))
        report.add(
            Check(
                "reverter",
                OK,
                f"sudo advbrctl migrate --rollback={result['cofre']}",
            )
        )


def cmd_doctor(report: Report) -> None:
    cmd_version(report)
    cmd_check_deps(report)
    cmd_check_pcsc(report)
    cmd_check_pkcs11(report)
    cmd_check_browser(report)
    cmd_check_signer(report)
    cmd_check_native(report)
    cmd_check_packages(report)
    cmd_check_isolation(report)
    for check in runtime_permissions():
        report.add(check)
    info = daemon_status()
    if info is None:
        report.add(Check("daemon", OK, "parado (sobe sob demanda pelo Firefox)"))
    else:
        report.add(
            Check(
                "daemon",
                OK,
                f"pid {info.get('pid')}, {info.get('clientes')}, display {info.get('display')}",
            )
        )
    stale = os.path.exists(socket_path(_COMPONENT["name"])) and info is None
    if stale:
        report.add(
            Check(
                "socket obsoleto",
                WARN,
                f"{socket_path()} existe sem daemon",
                "o próximo comando do navegador recria o socket",
            )
        )


COMMANDS = {
    "version": cmd_version,
    "status": cmd_status,
    "doctor": cmd_doctor,
    "check-deps": cmd_check_deps,
    "check-browser": cmd_check_browser,
    "check-pcsc": cmd_check_pcsc,
    "check-pkcs11": cmd_check_pkcs11,
    "check-signer": cmd_check_signer,
    "check-native": cmd_check_native,
    "check-packages": cmd_check_packages,
    "check-isolation": cmd_check_isolation,
    "migrate": cmd_migrate,
}

HELP = f"""\
advbrctl {__version__} — diagnóstico do {PROGRAM_NAME}

Uso: advbrctl <comando> [--json] [--component=websigner|certisign]

Comandos:
  status         estado do daemon em execução (não inicia nada)
  doctor         verificação completa do ambiente
  version        versão do componente e do Python
  check-deps     ferramentas externas necessárias
  check-browser  manifestos de Native Messaging e Firefox
  check-pcsc     serviço PC/SC, driver CCID e token USB
  check-pkcs11   módulos p11-kit e dependências do libaetpkss
  check-signer   componentes dos assinadores e backend escolhido
  check-native   prontidão nativa por componente
  check-packages pacotes instalados e dono dos arquivos do SafeSign
  check-isolation isolamento do Brave Origin nos módulos p11-kit ativos
  migrate        plano de migração do SafeSign (--apply aplica, --rollback reverte)

Códigos de saída: 0 ok (avisos não reprovam), 1 problema, 2 uso incorreto,
3 não aplicável. Nenhum comando pede PIN, abre interface ou altera a instalação.
"""


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        sys.stdout.write(HELP)
        return EXIT_OK if args else EXIT_USAGE
    command = args[0]
    json_mode = "--json" in args[1:]
    _MIGRATE.update(mode="plan", journal=None)
    _COMPONENT["name"] = "websigner"
    options = [arg for arg in args[1:] if arg != "--json"]
    if command == "migrate" and options:
        if len(options) == 2 and options[0] == "--rollback" and os.path.isabs(options[1]):
            options = ["--rollback=" + options[1]]
        if len(options) != 1 or (options[0] != "--apply" and not options[0].startswith("--rollback=/")):
            return EXIT_USAGE
    for arg in options:
        if arg.startswith("--component=") or arg.startswith("--componente="):
            _COMPONENT["name"] = arg.split("=", 1)[1].strip() or "websigner"
        elif arg in ("--apply", "--aplicar"):
            _MIGRATE["mode"] = "apply"
        elif arg == "--rollback":
            _MIGRATE["mode"] = "rollback"
        elif arg.startswith("--rollback="):
            _MIGRATE["mode"] = "rollback"
            _MIGRATE["journal"] = arg.split("=", 1)[1].strip()
        elif arg.startswith("--journal="):
            _MIGRATE["journal"] = arg.split("=", 1)[1].strip()
    if command not in COMMANDS:
        sys.stderr.write(f"advbrctl: comando desconhecido: {command}\n\n{HELP}")
        return EXIT_USAGE

    report = Report(command=command)
    handler = COMMANDS[command]
    try:
        if command == "status":
            return handler(report, json_mode)  # type: ignore[misc]
        handler(report)  # type: ignore[misc]
    except (AdvBrError, migration.MigrationError, OSError) as error:
        sys.stderr.write(f"advbrctl: {error}\n")
        return EXIT_PROBLEM

    if json_mode:
        print(json.dumps(report.as_dict(), ensure_ascii=False, sort_keys=True, indent=2))
    else:
        print(report.render())
    return report.exit_code() if command != "version" else EXIT_OK


__all__ = [
    "main",
    "Report",
    "Check",
    "EXIT_OK",
    "EXIT_PROBLEM",
    "EXIT_USAGE",
    "EXIT_NOT_APPLICABLE",
    "elf_needed",
    "missing_libraries",
    "usb_devices",
]
