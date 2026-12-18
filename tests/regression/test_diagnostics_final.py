"""Regressões do diagnóstico final (Passo 5): SafeSign, Firefox, p11-kit."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from advbr_websigner import ctl, firefox, pkcs11


def _state(checks, name):
    for check in checks:
        if check.name == name:
            return check
    raise AssertionError(f"verificação ausente: {name}; existentes: {[c.name for c in checks]}")


class SafeSignChecksTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = tempfile.mkdtemp(prefix="advbr-diag-ss-", dir="/tmp")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.main = os.path.join(self.root, "libaetpkss.so")
        Path(self.main).write_bytes(b"\x7fELF fake")
        self.links = [
            os.path.join(self.root, "link-base.so"),
            os.path.join(self.root, "libaetpkss.so.3"),
            os.path.join(self.root, "adv-br.so"),
        ]
        os.symlink(self.main, self.links[0])
        os.symlink(self.main, self.links[1])
        os.symlink(self.main, self.links[2])

    def checks(self):
        with mock.patch.object(ctl, "elf_soname", return_value="libaetpkss.so.3"), \
                mock.patch.object(ctl, "missing_libraries", return_value=[]):
            return ctl.safesign_checks(
                main_path=self.main,
                link_paths=self.links,
                expected_soname="libaetpkss.so.3",
            )

    def test_cenario_correto(self):
        checks = self.checks()
        self.assertTrue(all(check.state == ctl.OK for check in checks))

    def test_ausencia_do_link_soname(self):
        os.unlink(self.links[1])
        link_check = _state(self.checks(), "links do SafeSign")
        self.assertEqual(link_check.state, ctl.FAIL)
        self.assertIn("libaetpkss.so.3", link_check.detail)
        self.assertIn("ausente", link_check.detail)

    def test_soname_incorreto(self):
        with mock.patch.object(ctl, "elf_soname", return_value="libaetpkss.so.2"), \
                mock.patch.object(ctl, "missing_libraries", return_value=[]):
            checks = ctl.safesign_checks(
                main_path=self.main, link_paths=self.links,
                expected_soname="libaetpkss.so.3",
            )
        self.assertEqual(_state(checks, "libaetpkss SONAME").state, ctl.FAIL)

    def test_link_quebrado(self):
        os.unlink(self.links[2])
        os.symlink(os.path.join(self.root, "inexistente.so"), self.links[2])
        link_check = _state(self.checks(), "links do SafeSign")
        self.assertEqual(link_check.state, ctl.FAIL)
        self.assertIn("quebrado", link_check.detail)

    def test_links_apontando_para_drivers_diferentes(self):
        outro = os.path.join(self.root, "outro.so")
        Path(outro).write_bytes(b"\x7fELF outro")
        os.unlink(self.links[1])
        os.symlink(outro, self.links[1])
        link_check = _state(self.checks(), "links do SafeSign")
        self.assertEqual(link_check.state, ctl.FAIL)
        self.assertIn("outro driver", link_check.detail)

    def test_biblioteca_principal_indisponivel(self):
        os.unlink(self.main)
        checks = self.checks()
        self.assertEqual(_state(checks, "libaetpkss principal").state, ctl.FAIL)
        self.assertEqual(_state(checks, "libaetpkss SONAME").state, ctl.FAIL)
        self.assertEqual(_state(checks, "libaetpkss dependências ELF").state, ctl.FAIL)


class BrowserDiagnosticsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = tempfile.mkdtemp(prefix="advbr-diag-browser-", dir="/tmp")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.user_dir = os.path.join(self.root, "user")
        self.system_dir = os.path.join(self.root, "system")
        os.makedirs(self.user_dir)
        os.makedirs(self.system_dir)
        self.targets = {}
        for name, program in firefox.MANIFEST_PROGRAMS.items():
            path = os.path.join(self.root, "bin", os.path.basename(program))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            Path(path).write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            os.chmod(path, 0o755)
            self.targets[name] = path

    def write_manifest(self, directory, name, target, *, allowed=None):
        if allowed is None:
            allowed = list(firefox.MANIFEST_EXTENSIONS[name])
        path = os.path.join(directory, f"{name}.json")
        Path(path).write_text(json.dumps({
            "name": name,
            "description": "PKI Connector",
            "path": target,
            "type": "stdio",
            "allowed_extensions": allowed,
        }), encoding="utf-8")
        return path

    def manifest_checks(self):
        with mock.patch.dict(firefox.MANIFEST_PROGRAMS, self.targets):
            return ctl.manifest_checks([self.user_dir, self.system_dir])

    def test_manifesto_de_sistema_valido(self):
        for name in self.targets:
            self.write_manifest(self.system_dir, name, self.targets[name])
        checks = self.manifest_checks()
        for name in self.targets:
            self.assertEqual(_state(checks, f"manifesto {name} (efetivo)").state, ctl.OK)
            self.assertEqual(_state(checks, f"manifesto {name} (instalado)").state, ctl.OK)

    def test_manifesto_sombreado_aponta_para_destino_antigo(self):
        name = "br.com.certisign.websigner"
        self.write_manifest(self.system_dir, name, self.targets[name])
        wrong = os.path.join(self.root, "bin", "launcher-antigo")
        Path(wrong).write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        os.chmod(wrong, 0o755)
        self.write_manifest(self.user_dir, name, wrong)
        checks = self.manifest_checks()
        effective = _state(checks, f"manifesto {name} (efetivo)")
        self.assertEqual(effective.state, ctl.FAIL)
        self.assertIn("destino efetivo inesperado", effective.detail)
        self.assertIn("sombreia", effective.detail)
        self.assertEqual(_state(checks, f"manifesto {name} (instalado)").state, ctl.OK)

    def test_extensao_certisign_ausente(self):
        profiles = [{"name": "default-release", "path": self.profile_with(
            {"id": "websigner@softplan_com_br", "version": "2.18.4", "active": True}
        )}]
        checks = ctl.extension_checks(profiles)
        cert = _state(checks, "extensão br.com.certisign.websigner")
        self.assertEqual(cert.state, ctl.FAIL)
        self.assertIn("ausente", cert.detail)
        self.assertEqual(_state(checks, "extensão br.com.softplan.webpki").state, ctl.OK)

    def test_extensao_certisign_desativada(self):
        profiles = [{"name": "default-release", "path": self.profile_with(
            {"id": "websigner@certisign.com.br", "version": "2.17.7",
             "active": False, "userDisabled": True}
        )}]
        checks = ctl.extension_checks(profiles)
        cert = _state(checks, "extensão br.com.certisign.websigner")
        self.assertEqual(cert.state, ctl.FAIL)
        self.assertIn("desativada", cert.detail)

    def test_perfil_nao_identificado_e_desconhecido(self):
        checks = ctl.extension_checks([])
        for name in firefox.MANIFEST_EXTENSIONS:
            check = _state(checks, f"extensão {name}")
            self.assertEqual(check.state, ctl.WARN)
            self.assertIn("desconhecida", check.detail)

    def test_restricao_nao_e_sucesso(self):
        report = ctl.Report("check-browser")
        for check in ctl.extension_checks([]):
            report.add(check)
        self.assertEqual(report.state, "aviso")
        self.assertNotEqual(report.state, "ok")

    def profile_with(self, addon):
        profile = tempfile.mkdtemp(prefix="profile-", dir=self.root)
        Path(profile, "extensions.json").write_text(
            json.dumps({"addons": [addon]}), encoding="utf-8"
        )
        return profile

    def test_profiles_ini_localiza_perfil_e_lista(self):
        home = tempfile.mkdtemp(prefix="home-", dir=self.root)
        config = os.path.join(home, ".config")
        profile_dir = os.path.join(config, "mozilla", "firefox", "abc.default-release")
        os.makedirs(profile_dir)
        Path(config, "mozilla", "firefox", "profiles.ini").write_text(
            "[Profile0]\nName=default-release\nIsRelative=1\nPath=abc.default-release\n",
            encoding="utf-8",
        )
        Path(profile_dir, "extensions.json").write_text(
            json.dumps([{
                "id": "websigner@certisign.com.br", "version": "2.17.7",
                "active": True, "userDisabled": False, "appDisabled": False,
            }]), encoding="utf-8",
        )
        with mock.patch.dict(os.environ, {"HOME": home, "XDG_CONFIG_HOME": config}):
            status = firefox.extension_status(["websigner@certisign.com.br"])
        self.assertEqual(status["state"], "ativa")
        self.assertEqual(status["profiles_identified"], 1)


class Pkcs11LinksTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = tempfile.mkdtemp(prefix="advbr-diag-p11-", dir="/tmp")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.lib = os.path.join(self.root, "libaetpkss.so")
        Path(self.lib).write_bytes(b"\x7fELF")
        self.link_a = os.path.join(self.root, "link-a.so")
        self.link_b = os.path.join(self.root, "link-b.so")
        os.symlink(self.lib, self.link_a)
        os.symlink(self.lib, self.link_b)

    def module(self, directory, name, target):
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, name + ".module")
        Path(path).write_text(
            f"module: {target}\n"
            "disable-in: brave, brave-browser, brave-origin\n",
            encoding="utf-8",
        )

    def test_multiplos_links_nao_sao_modulos_duplicados(self):
        self.module(self.root, "a", self.link_a)
        modules = pkcs11.scan([(self.root, "usuario"), ("/nao/existe", "sistema")])
        self.assertEqual(pkcs11.duplicates(modules), {})

    def test_modulos_reais_com_links_diferentes_sao_duplicidade(self):
        user = os.path.join(self.root, "user")
        system = os.path.join(self.root, "system")
        self.module(user, "a", self.link_a)
        self.module(system, "b", self.link_b)
        modules = pkcs11.scan([(user, "usuario"), (system, "sistema")])
        repeated = pkcs11.duplicates(modules)
        self.assertEqual(len(repeated), 1)
        detail = " ".join(next(iter(repeated.values())))
        self.assertIn("a.module", detail)
        self.assertIn("b.module", detail)

    def test_isolamento_efetivo_nao_e_declarado_pela_configuracao(self):
        user = os.path.join(self.root, "user")
        self.module(user, "a", self.link_a)
        modules = pkcs11.scan([(user, "usuario"), ("/nao/existe", "sistema")])
        report = ctl.Report("check-isolation")
        with mock.patch.object(pkcs11, "scan", return_value=modules):
            ctl.cmd_check_isolation(report)
        self.assertEqual(_state(report.checks, "isolamento do Brave (configuração)").state, ctl.OK)
        effective = _state(report.checks, "isolamento efetivo do Brave")
        self.assertEqual(effective.state, ctl.WARN)
        self.assertIn("não observado", effective.detail)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
