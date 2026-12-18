"""Daemon: entrega única, concorrência, limites, encerramento e órfãos.

Os dois defeitos confirmados pelo Codex estão reproduzidos aqui:

* :class:`SingleExecutionTests` — comando não idempotente sem resposta é
  entregue **uma** vez ao assinador e o cliente recebe erro explícito;
* :class:`DisplayExhaustionTests` (em ``test_display.py``) — nenhum display
  ocupado é reaproveitado.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from support import (
    DaemonHarness,
    FAKE_SIGNER,
    AdvBrTestCase,
    open_fds,
    process_alive,
    processes_for_session,
    wait_until,
)


def _cmdline_has(pid: int, needle: str) -> bool:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as handle:
            return needle.encode() in handle.read()
    except OSError:
        return False

from advbr_websigner import daemon as daemon_module
from advbr_websigner import protocol


class DaemonCase(AdvBrTestCase):
    """Base que sobe um daemon isolado por teste."""

    fake_env: dict = {}
    suppress_ui = True

    def setUp(self) -> None:
        self.harness = DaemonHarness(
            fake_env=dict(self.fake_env),
            suppress_ui=self.suppress_ui,
            idle_timeout=600.0,
            no_firefox_grace=600.0,
        )
        self.addCleanup(self.harness.close)

    @property
    def daemon(self):
        return self.harness.daemon


class BasicRequestTests(DaemonCase):
    def test_get_version(self) -> None:
        raw = self.harness.request({"command": "getVersion"})
        self.assertEqual(json.loads(raw)["version"], "9.9.9-fake")

    def test_get_info(self) -> None:
        raw = self.harness.request({"command": "getInfo"})
        self.assertEqual(json.loads(raw)["info"], "fake")

    def test_json_invalido_recebe_erro_de_protocolo(self) -> None:
        sock = self.harness.connect()
        try:
            sock.sendall(b"\x0a\x00\x00\x00nao e json")
            header = sock.recv(4)
            size = int.from_bytes(header, "little")
            body = b""
            while len(body) < size:
                body += sock.recv(size - len(body))
            payload = json.loads(body)
            self.assertEqual(payload["code"], protocol.CODE_PROTOCOL)
        finally:
            sock.close()

    def test_sem_ui_configurada_recusa_com_erro_explicito(self) -> None:
        self.assertFrameIsError(
            self.harness.request({"command": "signData"}),
            protocol.CODE_DISPLAY,
        )

    def test_controle_status(self) -> None:
        info = self.harness.control("status")
        self.assertIsNotNone(info)
        self.assertEqual(info["uid"], os.geteuid())
        self.assertIn("componentes", info)

    def test_controle_ping(self) -> None:
        self.assertTrue(self.harness.control("ping")["ok"])

    def test_controle_desconhecido(self) -> None:
        info = self.harness.request({"advbr_ctl": "rm-rf"})
        self.assertEqual(json.loads(info)["code"], protocol.CODE_PROTOCOL)


class SingleExecutionTests(DaemonCase):
    """O teste que prova a correção do defeito de repetição."""

    fake_env = {"ADVBR_FAKE_MODE": "silent"}
    suppress_ui = False

    def setUp(self) -> None:
        os.environ["ADVBR_UI_MODE"] = "direct"
        self.addCleanup(os.environ.pop, "ADVBR_UI_MODE", None)
        self._ui_timeout = mock.patch.object(daemon_module, "UI_TIMEOUT", 0.4)
        self._ui_timeout.start()
        self.addCleanup(self._ui_timeout.stop)
        super().setUp()

    def test_assinatura_sem_resposta_executa_uma_vez(self) -> None:
        raw = self.harness.request({"command": "signData", "data": "sintetico"})
        payload = self.assertFrameIsError(raw, protocol.CODE_INDETERMINATE)
        self.assertIn("error", payload)
        executions = [item for item in self.harness.executions() if item == "signData"]
        self.assertEqual(len(executions), 1, f"execuções observadas: {self.harness.executions()}")

    def test_resultado_indeterminado_derruba_o_assinador(self) -> None:
        self.harness.request({"command": "signData"})
        wait_until(lambda: self.daemon.ui is None, timeout=3)
        self.assertIsNone(self.daemon.ui, "o processo contaminado deveria ter sido encerrado")

    def test_cada_assinatura_usa_processo_novo(self) -> None:
        """Processo contaminado é descartado: a próxima exige novo PIN."""
        pids = []

        def capture_pid() -> None:
            wait_until(
                lambda: self.daemon.ui is not None and self.daemon.ui.proc is not None,
                timeout=5,
            )
            if self.daemon.ui is not None and self.daemon.ui.proc is not None:
                pids.append(self.daemon.ui.proc.pid)

        watcher = threading.Thread(target=capture_pid)
        watcher.start()
        self.harness.request({"command": "signData"})
        watcher.join(timeout=5)
        self.assertTrue(pids, "não foi possível observar o processo do assinador")
        self.assertIsNone(self.daemon.ui, "o processo deveria ter sido encerrado")

        self.harness.request({"command": "signData"})
        self.assertEqual(len([x for x in self.harness.executions() if x == "signData"]), 2)
        # B1: o processo antigo é identificado por PID (não por cmdline) e
        # precisa ter morrido de verdade depois de contaminado.
        self.assertTrue(
            wait_until(lambda: not process_alive(pids[0]), timeout=5),
            "o assinador antigo continuou vivo",
        )

    def test_lista_de_certificados_tambem_nao_repete(self) -> None:
        self.harness.request({"command": "listCertificates"})
        self.assertEqual(
            len([x for x in self.harness.executions() if x == "listCertificates"]), 1
        )

    def test_comando_idempotente_pode_repetir(self) -> None:
        """``getVersion`` não tem efeito: repetir é seguro e deve responder."""
        raw = self.harness.request({"command": "getVersion"})
        self.assertEqual(json.loads(raw)["version"], "9.9.9-fake")


class FailureBeforeSendTests(DaemonCase):
    """Backend inexistente: falha anterior ao envio, nada executado."""

    suppress_ui = False

    def setUp(self) -> None:
        os.environ["ADVBR_UI_MODE"] = "direct"
        self.addCleanup(os.environ.pop, "ADVBR_UI_MODE", None)
        super().setUp()
        self.harness.backend_cmd  # já configurado no harness
        self.daemon.backend_cmd = ["/nao/existe/assinador"]
        self.daemon._drop_bg()
        self.daemon._teardown_ui()

    def test_erro_explicito_sem_execucao(self) -> None:
        raw = self.harness.request({"command": "signData"})
        self.assertFrameIsError(raw)
        self.assertEqual(self.harness.executions(), [])


class ConcurrencyTests(DaemonCase):
    def test_get_version_concorrente(self) -> None:
        results = []
        errors = []

        def worker() -> None:
            try:
                results.append(json.loads(self.harness.request({"command": "getVersion"})))
            except Exception as error:  # pragma: no cover
                errors.append(error)

        threads = [threading.Thread(target=worker) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 6)
        self.assertTrue(all(item["version"] == "9.9.9-fake" for item in results))

    def test_get_info_concorrente(self) -> None:
        results = []

        def worker() -> None:
            results.append(json.loads(self.harness.request({"command": "getInfo"})))

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertEqual(len(results), 4)

    def test_limite_de_clientes(self) -> None:
        socks = []
        try:
            for _ in range(daemon_module.MAX_CLIENTS):
                self.assertTrue(self.daemon.clients.acquire())
            self.assertFalse(self.daemon.clients.acquire())
            self.assertEqual(self.daemon.clients.snapshot()["recusados"], 1)
        finally:
            for _ in range(daemon_module.MAX_CLIENTS):
                self.daemon.clients.release()

    def test_sem_vazamento_de_descritores(self) -> None:
        self.harness.request({"command": "getVersion"})
        before = open_fds()
        for _ in range(12):
            self.harness.request({"command": "getVersion"})
        after = open_fds()
        self.assertLessEqual(after - before, 2, f"fds antes={before} depois={after}")

    def test_sem_processo_orfao_apos_encerrar(self) -> None:
        self.harness.request({"command": "getVersion"})
        pid = self.daemon.bg.proc.pid if self.daemon.bg and self.daemon.bg.proc else None
        self.assertIsNotNone(pid)
        self.daemon.shutdown()
        self.assertTrue(
            wait_until(
                lambda: not processes_for_session(self.harness.tmp.root),
                timeout=5,
            ),
            "sobrou processo da sessão deste teste",
        )


class LifecycleTests(DaemonCase):
    def test_ociosidade_encerra(self) -> None:
        self.daemon.idle_timeout = 0.3
        self.daemon.last_activity = time.monotonic() - 10
        self.assertTrue(wait_until(lambda: self.daemon.stop_event.is_set(), timeout=5))

    def test_firefox_encerrado_encerra(self) -> None:
        self.daemon.idle_timeout = 600
        self.daemon.no_firefox_grace = 0.2
        with mock.patch.object(daemon_module, "process_running", lambda *a, **k: False):
            self.assertTrue(wait_until(lambda: self.daemon.stop_event.is_set(), timeout=6))

    def test_firefox_presente_nao_encerra(self) -> None:
        self.daemon.idle_timeout = 600
        self.daemon.no_firefox_grace = 0.1
        with mock.patch.object(daemon_module, "process_running", lambda *a, **k: True):
            time.sleep(1.5)
        self.assertFalse(self.daemon.stop_event.is_set())

    def test_encerramento_espera_requisicao_em_curso(self) -> None:
        """Operação em andamento não pode ser morta no meio."""
        os.environ["ADVBR_UI_MODE"] = "direct"
        self.addCleanup(os.environ.pop, "ADVBR_UI_MODE", None)
        os.environ["ADVBR_FAKE_MODE"] = "slow"
        os.environ["ADVBR_FAKE_DELAY"] = "1.0"
        self.addCleanup(os.environ.pop, "ADVBR_FAKE_MODE", None)
        self.addCleanup(os.environ.pop, "ADVBR_FAKE_DELAY", None)
        self.daemon.suppress_ui = False
        self.daemon.ui_mode = "direct"

        result = {}

        def request() -> None:
            result["raw"] = self.harness.request({"command": "signData"}, timeout=30)

        thread = threading.Thread(target=request)
        thread.start()
        self.assertTrue(
            wait_until(lambda: "signData" in self.harness.executions(), timeout=10),
            "a requisição não chegou ao assinador",
        )
        started = time.monotonic()
        self.daemon.shutdown(wait_inflight=True)
        elapsed = time.monotonic() - started
        thread.join(timeout=30)
        self.assertEqual(json.loads(result.get("raw") or b"{}"), {"result": "signData", "ok": True})
        self.assertGreater(elapsed, 0.5, "o encerramento não esperou a requisição em curso")


class ProcessDetectionTests(AdvBrTestCase):
    def test_processo_atual_e_detectado(self) -> None:
        with open("/proc/self/comm", "r", encoding="utf-8") as handle:
            own = handle.read().strip()
        self.assertTrue(daemon_module.process_running(own, uid=os.geteuid()))

    def test_processo_inexistente(self) -> None:
        self.assertFalse(daemon_module.process_running("nao-existe-esse-processo"))

    def test_uid_diferente(self) -> None:
        self.assertFalse(daemon_module.process_running("python3", uid=os.geteuid() + 12345))


if __name__ == "__main__":
    unittest.main()
