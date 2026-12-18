"""2.1.0: componentes nativos, migração reversível e diagnóstico de prontidão.

O que se prova aqui, sem token e sem PIN:

* o host encontra o componente pela **declaração** (``component.json``) e recusa
  manifesto inválido, executável fora das raízes permitidas e nome desconhecido;
* as raízes de componentes são apenas as nativas;
* o backend nativo executa diretamente o binário do componente;
* a migração do SafeSign é simulação por padrão, grava cofre + manifesto quando
  aplicada e restaura arquivo e link no rollback;
* ``advbrctl check-native`` e ``advbrctl migrate`` respondem JSON estável.

Nada aqui toca ``/usr``, ``/etc``, ``/pkcs11`` de verdade: a raiz da migração é
redirecionada para um diretório temporário.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from support import CTL, LAUNCHER, PYTHON, SRC_DIR

sys.path.insert(0, SRC_DIR)

from advbr_websigner import backend, components, migration, paths  # noqa: E402


def _sha(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_executable(path: str, content: str = "#!/bin/sh\nexit 0\n") -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)
    os.chmod(path, 0o755)


class ManifestDiscoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = tempfile.mkdtemp(prefix="advbr-native-", dir="/tmp")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.base = os.path.join(self.root, "websigner")
        os.makedirs(self.base, exist_ok=True)
        self.binary = os.path.join(self.base, "bin", "websigner")
        _write_executable(self.binary)

    def _manifest(self, **overrides: object) -> str:
        payload = {
            "name": "websigner",
            "vendor": "Softplan",
            "version": None,
            "executable": self.binary,
            "resources": None,
            "protocol": "lacuna-webpki",
            "license": "proprietary-vendor",
        }
        payload.update(overrides)
        path = os.path.join(self.base, components.MANIFEST_NAME)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
        return path

    def test_manifesto_valido_e_usado(self) -> None:
        self._manifest()
        spec = components.discover("websigner", [self.root])
        self.assertIsNotNone(spec)
        assert spec is not None
        self.assertEqual(spec.executable, self.binary)
        self.assertEqual(spec.vendor, "Softplan")
        self.assertEqual(spec.manifest, os.path.join(self.base, components.MANIFEST_NAME))

    def test_nome_desconhecido_e_recusado(self) -> None:
        path = self._manifest(name="outro-assinador")
        with self.assertRaises(components.ManifestError):
            components.load_manifest(path)

    def test_executavel_fora_das_raizes_e_recusado(self) -> None:
        path = self._manifest(executable="/etc/passwd")
        with self.assertRaises(components.ManifestError):
            components.load_manifest(path)

    def test_manifesto_invalido_nao_derruba_o_layout_antigo(self) -> None:
        with open(os.path.join(self.base, components.MANIFEST_NAME), "w", encoding="utf-8") as handle:
            handle.write("{ isto não é json")
        spec = components.discover("websigner", [self.root])
        self.assertIsNotNone(spec, "o layout antigo deveria continuar valendo")
        assert spec is not None
        self.assertEqual(spec.executable, self.binary)
        self.assertIsNone(spec.manifest)

    def test_recursos_ausentes_deixam_o_componente_incompleto(self) -> None:
        self._manifest(resources=os.path.join(self.root, "nao-existe"))
        info = components.summary([self.root])["websigner"]
        self.assertEqual(info["state"], "incompleto")
        self.assertFalse(info["resources_ok"])

    def test_componente_ausente_nao_e_inventado(self) -> None:
        info = components.summary([self.root])["certisign"]
        self.assertEqual(info["state"], "ausente")


class NativeRootsTests(unittest.TestCase):
    """As raízes de componentes são apenas diretórios nativos."""

    def test_raizes_nativas_por_padrao(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ADVBR_ALLOW_LEGACY_COMPONENTS", None)
            candidatos = paths.components_dir_candidates()
        self.assertFalse(any(".var/app" in item for item in candidatos))
        self.assertTrue(any(item.endswith("/usr/lib/advbr/components") for item in candidatos))

    def test_backend_nativo_usa_binario_direto(self) -> None:
        root = tempfile.mkdtemp(prefix="advbr-nativo-", dir="/tmp")
        self.addCleanup(shutil.rmtree, root, True)
        binary = os.path.join(root, "websigner", "bin", "websigner")
        _write_executable(binary)
        with mock.patch.dict(os.environ, {"ADVBR_BACKEND": "native"}):
            chosen = backend.choose_backend("native", root, "websigner")
        argv = chosen.argv([], None)
        self.assertEqual(argv, [binary], f"argv inesperado: {argv}")


class MigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = tempfile.mkdtemp(prefix="advbr-mig-", dir="/tmp")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.state = os.path.join(self.root, "state")
        self._env = mock.patch.dict(
            os.environ,
            {"ADVBR_MIGRATION_ROOT": self.root, "XDG_STATE_HOME": self.state},
        )
        self._env.start()
        self.addCleanup(self._env.stop)

        self.lib = os.path.join(self.root, "usr/lib/advbr/safesign/libaetpkss.so")
        os.makedirs(os.path.dirname(self.lib), exist_ok=True)
        with open(self.lib, "wb") as handle:
            handle.write(b"biblioteca sintetica do fornecedor")
        self.lib_sha = _sha(self.lib)

        self.link = os.path.join(self.root, "usr/lib/libaetpkss.so")
        os.symlink("/usr/lib/advbr/safesign/libaetpkss.so", self.link)

        self.module = os.path.join(self.root, "etc/pkcs11/modules/advbr-safesign.module")
        os.makedirs(os.path.dirname(self.module), exist_ok=True)
        with open(self.module, "w", encoding="utf-8") as handle:
            handle.write("module: /usr/lib/advbr/safesign/libaetpkss.so\n")

    def _snapshot(self) -> dict:
        found = {}
        for base, _dirs, files in os.walk(self.root):
            for name in files:
                path = os.path.join(base, name)
                found[path] = _sha(path)
        return found

    def test_plano_classifica_arquivo_link_e_ausente(self) -> None:
        plano = {action.path: action for action in migration.plan()}
        self.assertEqual(plano["/usr/lib/advbr/safesign/libaetpkss.so"].action, "adotar")
        self.assertEqual(plano["/usr/lib/libaetpkss.so"].action, "adotar_link")
        self.assertEqual(plano["/pkcs11/adv-br.so"].action, "ausente")

    def test_simulacao_nao_escreve_nada(self) -> None:
        antes = self._snapshot()
        migration.apply(migration.plan(), dry_run=True)
        self.assertEqual(antes, self._snapshot())

    def test_aplicar_guarda_cofre_e_remove_original(self) -> None:
        resultado = migration.apply(migration.plan(), dry_run=False)
        self.assertFalse(os.path.exists(self.lib), "o arquivo original deveria sair do lugar")
        self.assertFalse(os.path.lexists(self.link), "o link deveria sair do lugar")
        cofre = str(resultado["cofre"])
        self.assertTrue(os.path.isdir(cofre))
        with open(os.path.join(cofre, migration.JOURNAL_NAME), encoding="utf-8") as handle:
            journal = json.load(handle)
        self.assertEqual(len(journal["movidos"]), 3)
        backup = [item for item in journal["movidos"] if item["tipo"] == "arquivo"][0]["backup"]
        self.assertEqual(_sha(backup), self.lib_sha)
        self.assertEqual(os.stat(backup).st_mode & 0o777, 0o600)

    def test_rollback_restaura_arquivo_e_link(self) -> None:
        resultado = migration.apply(migration.plan(), dry_run=False)
        restaurado = migration.rollback(str(resultado["cofre"]))
        self.assertEqual(len(restaurado["restaurados"]), 3)
        self.assertTrue(os.path.isfile(self.lib))
        self.assertEqual(_sha(self.lib), self.lib_sha)
        self.assertTrue(os.path.islink(self.link))
        self.assertEqual(os.readlink(self.link), "/usr/lib/advbr/safesign/libaetpkss.so")

    def test_arquivo_do_pacman_nao_e_migrado(self) -> None:
        with mock.patch.object(migration, "pacman_owner", return_value="advbr-safesign"):
            plano = {action.path: action for action in migration.plan()}
        self.assertEqual(plano["/usr/lib/advbr/safesign/libaetpkss.so"].action, "manter")
        self.assertEqual(plano["/usr/lib/advbr/safesign/libaetpkss.so"].owner, "advbr-safesign")

    def test_rollback_sem_cofre_e_recusado(self) -> None:
        with self.assertRaises(migration.MigrationError):
            migration.rollback()


class CtlNativeTests(unittest.TestCase):
    def _run(self, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
        base = dict(os.environ)
        base.update(env or {})
        base["PYTHONPATH"] = SRC_DIR
        base.pop("LD_LIBRARY_PATH", None)
        return subprocess.run(
            [PYTHON, "-B", CTL, *args],
            capture_output=True,
            text=True,
            timeout=60,
            env=base,
        )

    def test_check_native_responde_json_estavel(self) -> None:
        done = self._run("check-native", "--json")
        payload = json.loads(done.stdout)
        self.assertEqual(payload["comando"], "check-native")
        self.assertIn("verificacoes", payload)
        nomes = [item["verificacao"] for item in payload["verificacoes"]]
        self.assertIn("nativo: websigner", nomes)
        self.assertIn("dependência externa", nomes)
        self.assertIn("teste físico", nomes)

    def test_migrate_simulacao_nao_escreve(self) -> None:
        root = tempfile.mkdtemp(prefix="advbr-ctl-mig-", dir="/tmp")
        self.addCleanup(shutil.rmtree, root, True)
        lib = os.path.join(root, "usr/lib/advbr/safesign/libaetpkss.so")
        os.makedirs(os.path.dirname(lib), exist_ok=True)
        with open(lib, "wb") as handle:
            handle.write(b"x")
        antes = _sha(lib)
        done = self._run(
            "migrate",
            "--json",
            env={
                "ADVBR_MIGRATION_ROOT": root,
                "XDG_STATE_HOME": os.path.join(root, "state"),
            },
        )
        payload = json.loads(done.stdout)
        self.assertEqual(payload["comando"], "migrate")
        self.assertTrue(os.path.isfile(lib))
        self.assertEqual(_sha(lib), antes)
        self.assertFalse(os.path.exists(os.path.join(root, "state")), "a simulação criou estado")

    def test_help_lista_os_comandos_novos(self) -> None:
        done = self._run("--help")
        for comando in ("check-native", "check-packages", "check-isolation", "migrate"):
            self.assertIn(comando, done.stdout)

    def test_lancador_do_certisign_preserva_stdio(self) -> None:
        launcher = os.path.join(os.path.dirname(LAUNCHER), "advbr-certisign")
        with open(launcher, encoding="utf-8") as handle:
            conteudo = handle.read()
        self.assertIn("os.execvpe(", conteudo)
        self.assertIn("choose_backend(None, find_components_dir(), \"certisign\")", conteudo)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
