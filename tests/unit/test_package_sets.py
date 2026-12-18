"""Conjuntos aprovados de pacotes: transição, interrupção e reversão (Passo 3)."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from advbr_websigner import package_sets as ps


def _spec(name, version, arch="x86_64", artifact="pkg.tar.zst", digest="a" * 64):
    return {
        "name": name,
        "version": version,
        "arch": arch,
        "artifact": artifact,
        "sha256": digest,
    }


class ManifestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.manifest_path = self.base / "approved.json"

    def write_manifest(self, payload) -> Path:
        self.manifest_path.write_text(json.dumps(payload), encoding="utf-8")
        return self.manifest_path

    def payload(self):
        old = _spec("advbr-safesign", "20261203-2", artifact="old.zst", digest="1" * 64)
        new = _spec("advbr-safesign", "20261203-3", artifact="new.zst", digest="2" * 64)
        return {
            "schema": 1,
            "sets": {
                "rc2": {
                    "packages": {
                        "advbr-websigner": _spec("advbr-websigner", "2.1.0-2", "any", "host.zst", "3" * 64),
                        "advbr-safesign": old,
                        "advbr-softplan": _spec("advbr-softplan", "20261203-2", artifact="soft.zst", digest="4" * 64),
                        "advbr-certisign": _spec("advbr-certisign", "20261203-2", artifact="cert.zst", digest="5" * 64),
                        "advbr-native": _spec("advbr-native", "1-2", "any", "native.zst", "6" * 64),
                    }
                },
                "rc2-safe3": {
                    "base": "rc2",
                    "replace": {"advbr-safesign": new},
                },
            },
            "rollback_host": _spec("advbr-websigner", "2.0.0-4", "any", "rollback.zst", "7" * 64),
        }

    def test_manifesto_carrega_conjuntos_explicitos(self):
        manifest = ps.load_manifest(self.write_manifest(self.payload()))
        self.assertEqual(manifest["rc2"].packages["advbr-safesign"].version, "20261203-2")
        self.assertEqual(manifest["rc2-safe3"].packages["advbr-safesign"].version, "20261203-3")
        self.assertEqual(manifest.rollback_host.version, "2.0.0-4")

    def test_rejeita_pacote_desconhecido(self):
        payload = self.payload()
        payload["sets"]["rc2"]["packages"]["advbr-malicioso"] = _spec("advbr-malicioso", "1-1")
        with self.assertRaises(ps.PackageSetError):
            ps.load_manifest(self.write_manifest(payload))

    def test_rejeita_caminho_absoluto_ou_travessia(self):
        for artifact in ("/tmp/x.pkg.tar.zst", "../fora.pkg.tar.zst"):
            with self.subTest(artifact=artifact):
                payload = self.payload()
                payload["sets"]["rc2"]["packages"]["advbr-safesign"]["artifact"] = artifact
                with self.assertRaises(ps.PackageSetError):
                    ps.load_manifest(self.write_manifest(payload))

    def test_rejeita_hash_invalido(self):
        payload = self.payload()
        payload["rollback_host"]["sha256"] = "xyz"
        with self.assertRaises(ps.PackageSetError):
            ps.load_manifest(self.write_manifest(payload))


class MatchTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        path = base / "approved.json"
        path.write_text(json.dumps(_manifest_payload()), encoding="utf-8")
        self.manifest = ps.load_manifest(path)

    def test_conjunto_antigo_completo(self):
        installed = {
            "advbr-safesign": "20261203-2",
            "advbr-softplan": "20261203-2",
            "advbr-certisign": "20261203-2",
            "advbr-native": "1-2",
        }
        chosen = ps.match_installed(self.manifest, installed, host_version="2.1.0-2")
        self.assertEqual(chosen.name, "rc2")

    def test_reversao_aceita_safesign_novo(self):
        installed = {
            "advbr-safesign": "20261203-3",
            "advbr-softplan": "20261203-2",
            "advbr-certisign": "20261203-2",
            "advbr-native": "1-2",
        }
        chosen = ps.match_installed(self.manifest, installed, host_version="2.1.0-2")
        self.assertEqual(chosen.name, "rc2-safe3")

    def test_atualizacao_parcial_dentro_do_conjunto_aprovado(self):
        # Só o SafeSign novo instalado (outros componentes ausentes): pertence
        # ao conjunto aprovado rc2-safe3.
        chosen = ps.match_installed(
            self.manifest, {"advbr-safesign": "20261203-3"}, host_version="2.1.0-2"
        )
        self.assertEqual(chosen.name, "rc2-safe3")

    def test_falha_intermediaria_subconjunto_antigo(self):
        chosen = ps.match_installed(
            self.manifest, {"advbr-certisign": "20261203-2"}, host_version="2.1.0-2"
        )
        self.assertIn(chosen.name, ("rc2", "rc2-safe3"))

    def test_mistura_de_revisoes_e_recusada(self):
        installed = {
            "advbr-safesign": "20261203-3",
            "advbr-softplan": "20261203-2",
            "advbr-certisign": "20261203-9",  # versão arbitrária
        }
        with self.assertRaises(ps.PackageSetError):
            ps.match_installed(self.manifest, installed, host_version="2.1.0-2")

    def test_versao_arbitraria_de_safesign_e_recusada(self):
        with self.assertRaises(ps.PackageSetError):
            ps.match_installed(
                self.manifest, {"advbr-safesign": "20261203-4"}, host_version="2.1.0-2"
            )

    def test_host_fora_dos_conjuntos_e_recusado(self):
        with self.assertRaises(ps.PackageSetError):
            ps.match_installed(self.manifest, {}, host_version="9.9.9-1")


class ArtifactAndIntegrityTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.artifact = base / "safe.zst"
        self.artifact.write_bytes(b"conteudo local")
        digest = hashlib.sha256(self.artifact.read_bytes()).hexdigest()
        self.spec = ps.PackageSpec(
            name="advbr-safesign",
            version="20261203-3",
            arch="x86_64",
            artifact=self.artifact,
            relative_artifact="safe.zst",
            sha256=digest,
        )
        self.meta = {
            "Name": "advbr-safesign",
            "Version": "20261203-3",
            "Architecture": "x86_64",
            "Packager": "Unknown Packager",
            "Build Date": "Mon 14 Dec 2026 05:03:12 PM -04",
        }

    def test_artefato_valido(self):
        with mock.patch.object(ps, "artifact_metadata", return_value=dict(self.meta)):
            self.assertEqual(ps.verify_artifact(self.spec)["Name"], "advbr-safesign")

    def test_hash_divergente_recusado(self):
        self.artifact.write_bytes(b"adulterado")
        with mock.patch.object(ps, "artifact_metadata", return_value=dict(self.meta)):
            with self.assertRaises(ps.PackageSetError):
                ps.verify_artifact(self.spec)

    def test_link_simbolico_recusado(self):
        link = self.artifact.parent / "link.zst"
        link.symlink_to(self.artifact)
        spec = ps.PackageSpec(
            name=self.spec.name, version=self.spec.version, arch=self.spec.arch,
            artifact=link, relative_artifact="link.zst", sha256=self.spec.sha256,
        )
        with self.assertRaises(ps.PackageSetError):
            ps.verify_artifact(spec)

    def test_metadado_do_pacote_instalado_divergente_recusado(self):
        installed = dict(self.meta, **{"Build Date": "outra data"})
        with mock.patch.object(ps, "installed_metadata", return_value=installed):
            with mock.patch.object(ps, "_run") as run:
                with self.assertRaises(ps.PackageSetError):
                    ps.verify_installed(self.spec, self.meta)

    def test_pacman_qkk_com_arquivo_alterado_recusado(self):
        fake = mock.Mock(returncode=0, stdout="advbr-safesign: 16 total files, 1 altered file\n")
        with mock.patch.object(ps, "installed_metadata", return_value=dict(self.meta)):
            with mock.patch.object(ps, "_run", return_value=fake):
                with self.assertRaises(ps.PackageSetError):
                    ps.verify_installed(self.spec, self.meta)


def _manifest_payload():
    return {
        "schema": 1,
        "sets": {
            "rc2": {
                "packages": {
                    "advbr-websigner": _spec("advbr-websigner", "2.1.0-2", "any", "h.zst", "1" * 64),
                    "advbr-safesign": _spec("advbr-safesign", "20261203-2", artifact="s2.zst", digest="2" * 64),
                    "advbr-softplan": _spec("advbr-softplan", "20261203-2", artifact="sp.zst", digest="3" * 64),
                    "advbr-certisign": _spec("advbr-certisign", "20261203-2", artifact="cs.zst", digest="4" * 64),
                    "advbr-native": _spec("advbr-native", "1-2", "any", "n.zst", "5" * 64),
                }
            },
            "rc2-safe3": {
                "base": "rc2",
                "replace": {
                    "advbr-safesign": _spec("advbr-safesign", "20261203-3", artifact="s3.zst", digest="6" * 64)
                },
            },
        },
        "rollback_host": _spec("advbr-websigner", "2.0.0-4", "any", "old.zst", "7" * 64),
    }
