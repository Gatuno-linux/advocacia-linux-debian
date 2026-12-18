"""Execução do assinador pelo backend nativo do componente.

O backend roda o binário do componente diretamente:

    <componentes>/websigner/bin/websigner   (Softplan Web Signer / Lacuna)
    <componentes>/certisign/bin/certisign   (Certisign Web Signer)

Ambiente explícito do componente:

* ``LD_LIBRARY_PATH`` com as bibliotecas de apoio do próprio componente
  (``<componentes>/<nome>/lib`` e ``pkcs11``);
* ``LD_PRELOAD=libgcc_s.so.1`` para drivers que usam símbolos de ``libgcc_s``
  sem declarar ``DT_NEEDED`` (caso do ``libserproidp11.so``);
* ``DISPLAY``/``XAUTHORITY`` do Xwayland dedicado quando o comando abre UI;
* nenhum ``/etc/pkcs11/modules`` recriado a cada execução: o p11-kit do host lê
  os módulos reais.

Não há cópia de ``eToken*.conf`` para ``/etc`` nem criação de
``~/.config/serproid/certificados``: o token suportado é o GD StarSign CUT via
SafeSign, e efeitos colaterais em ``$HOME`` são evitados.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from . import components as components_module
from .diag import get_logger
from .errors import BackendNotConfigured, BackendUnavailable
from .paths import bool_from_env, data_home

#: Chaves de componente reconhecidas (mesmas do lançador do AdvBr).
COMPONENT_WEBSIGNER = "websigner"
COMPONENT_CERTISIGN = "certisign"

@dataclass(frozen=True)
class Component:
    """Um componente instalado, pronto para ser executado."""

    key: str
    binary: str
    support_libs: List[str] = field(default_factory=list)
    spec: Optional[object] = None

    def exists(self) -> bool:
        return os.path.isfile(self.binary) and os.access(self.binary, os.X_OK)


def component_dir(components: Optional[str], key: str) -> Optional[str]:
    if not components:
        return None
    path = os.path.join(components, key)
    return path if os.path.isdir(path) else None


def resolve_component(components: Optional[str], key: str) -> Optional[Component]:
    """Localiza o componente pela **declaração** dele, não pelo palpite.

    Ordem (2.1.0): ``component.json`` na raiz do componente; se não houver
    manifesto, o layout ``<raiz>/<chave>/bin/<chave>`` da 2.0.x — que é o que a
    árvore do AdvBr usa e o que os testes montam.
    """
    roots = [components] if components else None
    spec = components_module.discover(key, roots)
    if spec is None:
        return None
    # M4: só as bibliotecas **deste** componente. Antes, ``lib`` e ``pkcs11``
    # de todos os componentes entravam no LD_LIBRARY_PATH — o assinador da
    # Softplan carregava biblioteca do Certisign e vice-versa.
    return Component(
        key=key,
        binary=spec.executable,
        support_libs=components_module.support_libraries(spec),
        spec=spec,
    )


#: Locais onde o SafeSign nativo pode estar, em ordem de precedência. O pacote
#: ``advbr-safesign`` instala em ``/usr/lib/advbr/safesign``; os dados do AdvBr
#: continuam aceitos como origem de leitura, nunca como dependência.
SAFESIGN_LIBRARY_PATHS = (
    "/usr/lib/advbr/safesign/libaetpkss.so",
    "/usr/lib/libaetpkss.so",
)


def pkcs11_module_path(components: Optional[str]) -> Optional[str]:
    """Caminho do ``libaetpkss.so`` efetivamente disponível.

    Ordem: instalação nativa (pacote) e, só depois, os dados do AdvBr. É o que
    permite o caminho nativo e mantém a leitura do que já existe.
    """
    for candidate in SAFESIGN_LIBRARY_PATHS:
        if os.path.isfile(candidate):
            return candidate
    if not components:
        return None
    candidate = os.path.join(components, "safesign", "pkcs11", "libaetpkss.so")
    return candidate if os.path.isfile(candidate) else None


def installed_components(components: Optional[str]) -> Dict[str, bool]:
    """Mapa chave -> instalado, para o diagnóstico."""
    return {
        COMPONENT_WEBSIGNER: resolve_component(components, COMPONENT_WEBSIGNER) is not None,
        COMPONENT_CERTISIGN: resolve_component(components, COMPONENT_CERTISIGN) is not None,
        "safesign": pkcs11_module_path(components) is not None,
    }


def certisign_resource_dir() -> str:
    """Caminho absoluto que o Certisign usa para os ``.glade``.

    O binário abre ``/opt/certisign-websigner/res/*.glade`` por caminho fixo
    (verificado com ``strings``); o caminho é criado pelo pacote Arch
    ``advbr-certisign``.
    """
    return "/opt/certisign-websigner/res"


def certisign_resources_ok() -> bool:
    return components_module.resources_valid(certisign_resource_dir())


#: Variáveis de carregamento dinâmico que NÃO podem chegar ao componente
#: proprietário. Herdadas de ambientes que embarcam o próprio runtime, elas
#: trocam as bibliotecas do processo filho e derrubam o assinador antes de ele
#: responder; em mãos erradas, injetam código num binário que manipula
#: certificado. Quem decide o que entra é :meth:`NativeBackend.env`, e só o que
#: o componente precisa.
UNSAFE_INHERITED = ("LD_LIBRARY_PATH", "LD_PRELOAD", "LD_AUDIT")


def clean_env() -> Dict[str, str]:
    """Cópia de ``os.environ`` sem as variáveis de carregamento dinâmico."""
    return {key: value for key, value in os.environ.items() if key not in UNSAFE_INHERITED}


def _start_sanitized_reader(stream, name: str) -> None:
    """Conteúdo de terceiros nunca é registrado, nem no modo diagnóstico."""
    import threading

    def drain():
        total = 0
        with stream:
            while chunk := stream.read(4096):
                total += len(chunk)
        if total:
            get_logger().debug("stderr do componente descartado (%d bytes)", total)

    threading.Thread(target=drain, name="advbr-stderr", daemon=True).start()


class Backend:
    """Contrato mínimo de um backend de assinador."""

    name = "?"

    def argv(self, extra_args: Sequence[str], display: Optional[str]) -> List[str]:
        raise NotImplementedError

    def env(self, display: Optional[str] = None, auth_path: Optional[str] = None) -> Dict[str, str]:
        raise NotImplementedError

    def spawn(self, extra_args: Sequence[str], display_env: Optional[Dict[str, str]] = None):
        """Inicia o processo do assinador com stdin/stdout em pipe."""
        env = clean_env()
        if display_env:
            # M4: o ambiente gráfico é um contrato de duas variáveis. Antes, o
            # que viesse no dicionário era injetado inteiro — inclusive
            # variáveis de carregamento que o ``clean_env`` acabara de remover.
            for key in ("DISPLAY", "XAUTHORITY"):
                value = display_env.get(key)
                if value:
                    env[key] = value
        display = env.get("DISPLAY") if display_env else None
        auth = env.get("XAUTHORITY") if display_env else None
        env.update(self.env(display=display, auth_path=auth))
        # Opcional: contar bytes, sem registrar texto do fornecedor.
        capture_stderr = bool_from_env("ADVBR_BACKEND_STDERR")
        stderr_target: object = subprocess.PIPE if capture_stderr else subprocess.DEVNULL
        try:
            proc = subprocess.Popen(
                self.argv(extra_args, display if display_env else None),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=stderr_target,
                env=env,
                bufsize=0,
                start_new_session=True,
            )
        except OSError as error:
            raise BackendUnavailable(f"{self.name}: não foi possível executar ({error.strerror})")
        if capture_stderr and proc.stderr is not None:
            _start_sanitized_reader(proc.stderr, self.name)
        get_logger().info("backend %s iniciado (pid %d)", self.name, proc.pid)
        return proc


class NativeBackend(Backend):
    """Executa o binário do componente diretamente."""

    name = "nativo"

    def __init__(self, component: Component) -> None:
        self.component = component
        self.name = f"nativo:{component.key}"

    def argv(self, extra_args: Sequence[str], display: Optional[str]) -> List[str]:
        return [self.component.binary, *extra_args]

    def env(self, display: Optional[str] = None, auth_path: Optional[str] = None) -> Dict[str, str]:
        env: Dict[str, str] = {}
        libs = [path for path in self.component.support_libs if os.path.isdir(path)]
        if libs:
            # Só as bibliotecas do próprio componente: o ambiente de quem
            # chamou não entra aqui (ver ``UNSAFE_INHERITED``).
            env["LD_LIBRARY_PATH"] = ":".join(libs)
        env["LD_PRELOAD"] = "libgcc_s.so.1"
        if display:
            env["DISPLAY"] = display
        if auth_path:
            env["XAUTHORITY"] = auth_path
        if self.component.key == COMPONENT_WEBSIGNER:
            env.update(dotnet_environment())
        # O componente precisa do próprio diretório de dados por perto; nada de
        # XDG_DATA_HOME trocado, senão ele não acha o que já foi instalado.
        return env

    def describe(self) -> str:
        return f"{self.component.key} em {self.component.binary}"


def choose_backend(kind: Optional[str], components: Optional[str],
                   key: str = COMPONENT_WEBSIGNER) -> Backend:
    """Seleciona o backend nativo do componente, falhando explicitamente."""
    requested = (kind or os.environ.get("ADVBR_BACKEND") or "auto").strip().lower()
    if key not in components_module.KNOWN_COMPONENTS:
        raise BackendNotConfigured("componente inválido")
    if requested not in ("auto", "native", "nativo", ""):
        raise BackendNotConfigured("backend não suportado: use native/auto")
    component = resolve_component(components, key)
    if component is None or not component.exists():
        raise BackendNotConfigured(f"componente nativo ausente: {key}")
    if key == COMPONENT_CERTISIGN:
        spec = component.spec
        if (not spec.manifest or spec.protocol != "certisign-pki-connector"
                or spec.resources != certisign_resource_dir()
                or not certisign_resources_ok()):
            raise BackendNotConfigured("Certisign: manifesto ou recursos ausentes ou incompatíveis")
    return NativeBackend(component)


def dotnet_environment() -> Dict[str, str]:
    """Ambiente que o ``websigner`` nativo precisa no Arch/CachyOS.

    Dois pontos, ambos medidos nesta estação (ver docs/compatibility.md):

    1. **Extração do bundle**: o ``websigner`` é um pacote *single-file* do .NET;
       sem um diretório de extração gravável ele aborta. Apontamos para um
       diretório privado do usuário, dentro do runtime, em vez de deixar o
       padrão (que pode cair em ``/tmp`` compartilhado).
    2. **ICU**: o binário embute .NET 8, que não reconhece o ICU 78 do Arch —
       aborta com "Couldn't find a valid ICU package". Com
       ``DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1`` ele responde normalmente
       (``getVersion`` devolve 2.15.0). Quem preferir ICU completo pode instalar
       um ICU compatível e definir ``ADVBR_DOTNET_GLOBALIZATION=icu``.
    """
    from .paths import bool_from_env, ensure_runtime_dir

    env: Dict[str, str] = {}
    try:
        runtime = ensure_runtime_dir()
        extract = os.path.join(runtime, "dotnet-extract")
        os.makedirs(extract, mode=0o700, exist_ok=True)
        env["DOTNET_BUNDLE_EXTRACT_BASE_DIR"] = extract
    except OSError:
        pass
    if bool_from_env("ADVBR_DOTNET_GLOBALIZATION_INVARIANT", True):
        env.setdefault("DOTNET_SYSTEM_GLOBALIZATION_INVARIANT", "1")
        env.setdefault("DOTNET_CLI_TELEMETRY_OPTOUT", "1")
        env.setdefault("DOTNET_NOLOGO", "1")
    return env


def component_summary(components: Optional[str]) -> Dict[str, object]:
    """Resumo sem dado pessoal, para ``advbrctl`` e para o handoff."""
    module = pkcs11_module_path(components)
    return {
        "componentes_dir": components,
        "diretorio_esperado": components or data_home(),
        "instalados": installed_components(components),
        "pkcs11_safesign": module,
        "pkcs11_safesign_presente": module is not None,
        "certisign_res": certisign_resource_dir(),
        "certisign_res_presente": certisign_resources_ok(),
    }


def json_dump(payload: Dict[str, object]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


__all__ = [
    "COMPONENT_WEBSIGNER",
    "COMPONENT_CERTISIGN",
    "Component",
    "Backend",
    "NativeBackend",
    "component_dir",
    "resolve_component",
    "pkcs11_module_path",
    "installed_components",
    "certisign_resource_dir",
    "certisign_resources_ok",
    "dotnet_environment",
    "choose_backend",
    "component_summary",
    "json_dump",
]
