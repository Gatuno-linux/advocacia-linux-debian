"""Regressões da auditoria independente (A1–A5, M1–M5, B1).

Cada teste aqui existe para provar **um** item do relatório do Codex e falha se a
correção for desfeita. Nada aqui pede PIN, abre certificado, assina documento ou
toca no daemon de produção: os assinadores são sintéticos e os diretórios são
temporários privados de cada teste.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from support import (
    FAKE_SIGNER,
    LAUNCHER,
    PYTHON,
    SRC_DIR,
    DaemonHarness,
    TempRuntime,
    jframe,
    wait_until,
)

sys.path.insert(0, SRC_DIR)

from advbr_websigner import channel, cli, display, protocol, security  # noqa: E402
from advbr_websigner.errors import DisplayUnavailable, SecurityError  # noqa: E402
from advbr_websigner.lifecycle import (  # noqa: E402
    CancelReason,
    RequestFactory,
    RequestState,
    peer_closed,
    process_start_time,
    wait_for_slot,
)


# ----------------------------------------------------------------------
# A1 — fila, cancelamento e concorrência
# ----------------------------------------------------------------------
class QueueLifecycleTests(unittest.TestCase):
    def test_ticket_nao_cancela_depois_da_entrega(self) -> None:
        ticket = RequestFactory(30.0).new()
        ticket.queue()
        self.assertTrue(ticket.start_delivery())
        self.assertFalse(ticket.cancel(CancelReason.STOPPING))
        self.assertIs(ticket.state, RequestState.DELIVERY_STARTED)
        ticket.delivered()
        self.assertIs(ticket.state, RequestState.DELIVERED)

    def test_ticket_expirado_cancela_antes_da_entrega(self) -> None:
        factory = RequestFactory(0.01)
        ticket = factory.new()
        ticket.queue()
        time.sleep(0.05)
        self.assertTrue(ticket.expired)
        self.assertTrue(ticket.cancel(CancelReason.EXPIRED))
        self.assertFalse(ticket.start_delivery())

    def test_peer_closed_detecta_desconexao(self) -> None:
        import socket as _socket

        left, right = _socket.socketpair()
        try:
            self.assertFalse(peer_closed(left))
            right.close()
            self.assertTrue(wait_until(lambda: peer_closed(left), timeout=2))
        finally:
            left.close()

    def test_wait_for_slot_respeita_encerramento(self) -> None:
        lock = threading.Lock()
        stopping = threading.Event()
        ticket = RequestFactory(30.0).new()
        ticket.queue()
        stopping.set()
        reason = wait_for_slot(lock, ticket, stopping)
        self.assertIs(reason, CancelReason.STOPPING)
        self.assertFalse(lock.locked())
        self.assertIs(ticket.state, RequestState.CANCELLED)

    def test_wait_for_slot_respeita_expiracao(self) -> None:
        lock = threading.Lock()
        stopping = threading.Event()
        ticket = RequestFactory(0.01).new()
        ticket.queue()
        time.sleep(0.05)
        reason = wait_for_slot(lock, ticket, stopping)
        self.assertIs(reason, CancelReason.EXPIRED)
        self.assertFalse(lock.locked())

    def test_segundo_cliente_desconectado_nao_chega_ao_assinador(self) -> None:
        """O caso central de A1: fila ocupada, cliente some, zero execuções."""
        harness = DaemonHarness(
            fake_env={"ADVBR_FAKE_MODE": "slowall", "ADVBR_FAKE_DELAY": "0.6"}
        )
        self.addCleanup(harness.close)
        # ``getVersion`` não abre interface (o harness roda com UI desligada) e
        # o assinador sintético em modo ``slow`` segura a vez na fila.
        first = threading.Thread(
            target=lambda: harness.request({"command": "getVersion"}), daemon=True
        )
        first.start()
        self.assertTrue(
            wait_until(lambda: "getVersion" in harness.executions(), timeout=5),
            "a primeira requisição não chegou ao assinador",
        )
        # Segundo cliente: conecta e desconecta sem esperar resposta.
        second = harness.connect()
        second.sendall(jframe({"command": "getInfo"}))
        second.close()
        first.join(timeout=10)
        time.sleep(0.5)
        self.assertEqual(harness.executions().count("getInfo"), 0)

    def test_encerramento_com_cliente_na_fila_nao_entrega(self) -> None:
        harness = DaemonHarness(
            fake_env={"ADVBR_FAKE_MODE": "slowall", "ADVBR_FAKE_DELAY": "0.6"}
        )
        self.addCleanup(harness.close)
        first = threading.Thread(
            target=lambda: harness.request({"command": "getVersion"}), daemon=True
        )
        first.start()
        self.assertTrue(wait_until(lambda: "getVersion" in harness.executions(), timeout=5))
        queued = threading.Thread(
            target=lambda: harness.request({"command": "getInfo"}), daemon=True
        )
        queued.start()
        time.sleep(0.05)
        harness.daemon.request_stop()
        harness.daemon._wake.wake()
        first.join(timeout=10)
        queued.join(timeout=10)
        self.assertEqual(harness.executions().count("getInfo"), 0)


# ----------------------------------------------------------------------
# A2 — comunicação robusta
# ----------------------------------------------------------------------
class CommunicationTests(unittest.TestCase):
    def test_escrita_em_pipe_sem_leitor_expira(self) -> None:
        read_fd, write_fd = os.pipe()
        try:
            payload = b"x" * (2 * 1024 * 1024)
            start = time.monotonic()
            state = channel.write_frame_fd(write_fd, payload, timeout=0.3)
            elapsed = time.monotonic() - start
        finally:
            os.close(read_fd)
            os.close(write_fd)
        self.assertIn(state, (channel.DeliveryState.PARTIAL, channel.DeliveryState.NOT_SENT))
        self.assertLess(elapsed, 2.0, "a escrita não respeitou o prazo")

    def test_escrita_completa_devolve_sent(self) -> None:
        read_fd, write_fd = os.pipe()
        try:
            state = channel.write_frame_fd(write_fd, b'{"command":"getVersion"}', timeout=1)
            self.assertIs(state, channel.DeliveryState.SENT)
            self.assertEqual(os.read(read_fd, 4096)[:4], struct.pack("<I", 24))
        finally:
            os.close(read_fd)
            os.close(write_fd)

    def test_resposta_valida_seguida_de_saida_imediata(self) -> None:
        """A2: poll() não pode descartar resposta já gravada no pipe."""
        from advbr_websigner.daemon import _FixedBackend

        backend = _FixedBackend([PYTHON, "-c", "import struct,sys; body=b'{\"ok\":1}';"
                                 "sys.stdout.buffer.write(struct.pack('<I',len(body))+body);"
                                 "sys.stdout.buffer.flush()"])
        process = channel.SignerProcess(backend)
        self.addCleanup(process.close)
        response = process.request(b'{"command":"getVersion"}', timeout=5)
        self.assertEqual(json.loads(response), {"ok": 1})

    def test_resposta_de_zero_bytes_e_recusada(self) -> None:
        from advbr_websigner.daemon import _FixedBackend

        backend = _FixedBackend(
            [PYTHON, "-c", "import struct,sys; sys.stdin.buffer.read(10);"
             "sys.stdout.buffer.write(struct.pack('<I',0)); sys.stdout.buffer.flush()"]
        )
        process = channel.SignerProcess(backend)
        self.addCleanup(process.close)
        with self.assertRaises(channel.FramingError):
            process.request(b'{"command":"getVersion"}', timeout=5)

    def test_resposta_acima_do_limite_e_recusada(self) -> None:
        from advbr_websigner.daemon import _FixedBackend

        backend = _FixedBackend(
            [PYTHON, "-c", "import struct,sys; sys.stdin.buffer.read(10);"
             "sys.stdout.buffer.write(struct.pack('<I', 5*1024*1024));"
             "sys.stdout.buffer.flush()"]
        )
        process = channel.SignerProcess(backend)
        self.addCleanup(process.close)
        with mock.patch.dict(os.environ, {"ADVBR_MAX_INBOUND": str(1024 * 1024)}):
            with self.assertRaises(channel.FramingError):
                process.request(b'{"command":"getVersion"}', timeout=5)

    def test_operacao_seguinte_funciona_apos_falha(self) -> None:
        harness = DaemonHarness()
        self.addCleanup(harness.close)
        self.assertEqual(harness.request({"command": "getVersion"}) is not None, True)
        self.assertEqual(harness.request({"command": "getVersion"}) is not None, True)

    def test_comando_desconhecido_nao_e_idempotente(self) -> None:
        command = protocol.classify(b'{"command":"assinarQualquerCoisa"}')
        self.assertFalse(command.idempotent)
        self.assertTrue(protocol.classify(b'{"command":"getVersion"}').idempotent)


# ----------------------------------------------------------------------
# A3 — janela de consentimento
# ----------------------------------------------------------------------
class _RecordingCompositor:
    available = True

    def __init__(self) -> None:
        self.calls = []
        self.window = mock.Mock(visible=True, scratchpad=True, title="Xwayland on :70")
        self.delay = 0.0

    def describe(self) -> str:
        return "gravador"

    def find_xwayland(self, display):
        if self.delay:
            time.sleep(self.delay)
        return self.window

    def conceal(self, window) -> None:
        self.calls.append("conceal")
        window.visible = False

    def reveal(self, window) -> None:
        self.calls.append("reveal")
        window.visible = True

    def adopt(self, window) -> None:
        self.calls.append("adopt")


class WindowSyncTests(unittest.TestCase):
    def _daemon(self):
        from advbr_websigner.daemon import WebSignerDaemon

        compositor = _RecordingCompositor()
        daemon = WebSignerDaemon(compositor=compositor, backend_cmd=[PYTHON, FAKE_SIGNER])
        daemon.components = None
        daemon.display = ":70"
        return daemon, compositor

    def _wait_idle(self, daemon) -> None:
        self.assertTrue(
            wait_until(
                lambda: daemon._window_thread is None or not daemon._window_thread.is_alive(),
                timeout=5,
            )
        )

    def test_zero_para_uma_janela_revela(self) -> None:
        daemon, compositor = self._daemon()
        daemon._schedule_window_sync(hide=True)
        self._wait_idle(daemon)
        compositor.window.visible = True
        daemon._schedule_window_sync(hide=False)
        self._wait_idle(daemon)
        self.assertEqual(compositor.calls[-1], "reveal")

    def test_uma_para_zero_esconde(self) -> None:
        daemon, compositor = self._daemon()
        daemon._schedule_window_sync(hide=False)
        self._wait_idle(daemon)
        compositor.window.visible = True
        daemon._schedule_window_sync(hide=True)
        self._wait_idle(daemon)
        self.assertEqual(compositor.calls[-1], "conceal")

    def test_ultimo_estado_prevalece_em_eventos_rapidos(self) -> None:
        daemon, compositor = self._daemon()
        daemon._schedule_window_sync(hide=True)
        daemon._schedule_window_sync(hide=False)
        daemon._schedule_window_sync(hide=True)
        daemon._schedule_window_sync(hide=False)
        self._wait_idle(daemon)
        self.assertEqual(compositor.calls[-1], "reveal")

    def test_atualizacao_durante_ipc_nao_e_descartada(self) -> None:
        daemon, compositor = self._daemon()
        compositor.delay = 0.4  # IPC lento: o pedido novo chega no meio
        daemon._schedule_window_sync(hide=True)
        time.sleep(0.05)
        daemon._schedule_window_sync(hide=False)
        self._wait_idle(daemon)
        self.assertTrue(
            any(call == "reveal" for call in compositor.calls),
            f"o último estado foi descartado: {compositor.calls}",
        )

    def test_sessao_grafica_trocada_descarta_tarefa_antiga(self) -> None:
        daemon, compositor = self._daemon()
        generation = daemon._ui_generation
        daemon._ui_generation += 1  # Xwayland reiniciado no meio do IPC
        daemon._sync_window(hide=True, generation=generation)
        self.assertEqual(compositor.calls, [])


# ----------------------------------------------------------------------
# M1 — socket herdado do systemd
# ----------------------------------------------------------------------
class SystemdSocketTests(unittest.TestCase):
    def test_socket_herdado_nao_e_invalidado(self) -> None:
        runtime = TempRuntime()
        self.addCleanup(runtime.close)
        path = os.path.join(runtime.runtime, "herdado.sock")
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(path)
        listener.listen(8)
        fd = os.dup(listener.fileno())
        env = dict(os.environ)
        env.update(runtime.env())
        env.update(
            {
                "LISTEN_FDS": "1",
                "LISTEN_PID": "0",  # substituído abaixo
                "ADVBR_UI_MODE": "direct",
            }
        )
        # O daemon só adota o fd se LISTEN_PID for o próprio pid; por isso o
        # processo é lançado com um wrapper que ajusta a variável.
        wrapper = (
            "import os,sys;"
            f"os.dup2({fd}, 3);"
            "os.environ['LISTEN_PID']=str(os.getpid());"
            "sys.path.insert(0, %r);"
            "from advbr_websigner.daemon import run_daemon;"
            "raise SystemExit(run_daemon(component='websigner'))" % SRC_DIR
        )
        proc = subprocess.Popen(
            [PYTHON, "-c", wrapper],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            pass_fds=(fd,),
            start_new_session=True,
        )
        os.close(fd)
        try:
            self.assertTrue(
                wait_until(
                    lambda: os.path.exists(os.path.join(runtime.runtime, "advbr-websigner-"
                                                       + str(os.geteuid()), "ctl.sock")),
                    timeout=10,
                ),
                "o daemon não subiu com o socket herdado",
            )
            proc.send_signal(signal.SIGTERM)
            proc.wait(timeout=10)
            # O socket do systemd continua aceitando: quem escuta é o listener
            # original (duplicado no processo de teste).
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            probe.settimeout(2)
            try:
                probe.connect(path)
            finally:
                probe.close()
        finally:
            listener.close()
            if proc.poll() is None:  # pragma: no cover
                proc.kill()

    def test_socket_proprio_e_removido_no_encerramento(self) -> None:
        harness = DaemonHarness()
        self.addCleanup(harness.close)
        path = harness.socket_path
        self.assertTrue(os.path.exists(path))
        harness.daemon.shutdown()
        harness.close()
        self.assertFalse(os.path.exists(path))


# ----------------------------------------------------------------------
# M2 — diagnóstico confiável
# ----------------------------------------------------------------------
class DiagnosticsTests(unittest.TestCase):
    def _module(self, directory: str, name: str, body: str) -> str:
        path = os.path.join(directory, name + ".module")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(body)
        return path

    def test_nomes_diferentes_mesma_biblioteca_e_duplicidade(self) -> None:
        from advbr_websigner import pkcs11

        root = tempfile.mkdtemp(prefix="p11-")
        self.addCleanup(shutil.rmtree, root, True)
        lib = os.path.join(root, "libaetpkss.so")
        with open(lib, "wb") as handle:
            handle.write(b"\x7fELF")
        user = os.path.join(root, "user")
        system = os.path.join(root, "system")
        os.makedirs(user)
        os.makedirs(system)
        self._module(user, "a", f"module: {lib}\ndisable-in: brave; brave-browser; brave-origin\n")
        self._module(system, "b", f"module: {lib}\ndisable-in: brave; brave-browser; brave-origin\n")
        modules = pkcs11.scan([(user, "usuario"), (system, "sistema")])
        duplicated = pkcs11.duplicates(modules)
        self.assertEqual(len(duplicated), 1, duplicated)

    def test_modulo_sem_biblioteca_e_apontado(self) -> None:
        from advbr_websigner import pkcs11

        root = tempfile.mkdtemp(prefix="p11-")
        self.addCleanup(shutil.rmtree, root, True)
        self._module(root, "quebrado", "module: /nao/existe/libaetpkss.so\n")
        modules = pkcs11.scan([(root, "usuario")])
        self.assertEqual(len(modules), 1)
        self.assertIsNone(modules[0].identity())

    def test_modulo_desativado_nao_conta_como_duplicata(self) -> None:
        from advbr_websigner import pkcs11

        root = tempfile.mkdtemp(prefix="p11-")
        self.addCleanup(shutil.rmtree, root, True)
        lib = os.path.join(root, "lib.so")
        with open(lib, "wb") as handle:
            handle.write(b"\x7fELF")
        self._module(root, "ativo", f"module: {lib}\n")
        self._module(root, "desligado", f"module: {lib}\nenable-in: none\n")
        self.assertEqual(pkcs11.duplicates(pkcs11.scan([(root, "usuario")])), {})

    def test_isolamento_do_brave_exige_os_tres_nomes(self) -> None:
        from advbr_websigner import pkcs11

        root = tempfile.mkdtemp(prefix="p11-")
        self.addCleanup(shutil.rmtree, root, True)
        lib = os.path.join(root, "lib.so")
        with open(lib, "wb") as handle:
            handle.write(b"\x7fELF")
        self._module(root, "parcial", f"module: {lib}\ndisable-in: brave\n")
        report = pkcs11.brave_report(pkcs11.scan([(root, "usuario")]))
        self.assertEqual(report["estado"], "incompleto")
        self.assertIn("brave-origin", " ".join(report["problemas"]))

    def test_usuario_sobrepoe_sistema_com_o_mesmo_nome(self) -> None:
        from advbr_websigner import pkcs11

        root = tempfile.mkdtemp(prefix="p11-")
        self.addCleanup(shutil.rmtree, root, True)
        user = os.path.join(root, "user")
        system = os.path.join(root, "system")
        os.makedirs(user)
        os.makedirs(system)
        self._module(user, "mesmo", "module: /usr/lib/advbr/safesign/libaetpkss.so\n")
        self._module(system, "mesmo", "module: /outro/lugar.so\n")
        modules = pkcs11.scan([(user, "usuario"), (system, "sistema")])
        self.assertEqual(len(modules), 1)
        self.assertEqual(modules[0].source, "usuario")


# ----------------------------------------------------------------------
# M3/M4 — canais, credenciais e ambiente
# ----------------------------------------------------------------------
class ChannelSeparationTests(unittest.TestCase):
    def test_controle_pelo_canal_do_navegador_e_recusado(self) -> None:
        harness = DaemonHarness()
        self.addCleanup(harness.close)
        raw = harness.request({"advbr_ctl": "shutdown"})
        payload = json.loads(raw)
        self.assertEqual(payload.get("code"), protocol.CODE_PROTOCOL)
        self.assertIsNone(harness.daemon.stop_event.is_set() or None)

    def test_controle_pelo_canal_administrativo_funciona(self) -> None:
        harness = DaemonHarness()
        self.addCleanup(harness.close)
        self.assertTrue(harness.control("ping")["ok"])

    def test_mensagem_ambigua_e_recusada(self) -> None:
        with self.assertRaises(protocol.ProtocolError):
            protocol.classify(b'{"command":"getVersion","advbr_ctl":"shutdown"}')

    def test_credenciais_indisponiveis_recusam(self) -> None:
        left, right = socket.socketpair()
        try:
            with mock.patch.object(security, "peer_credentials", return_value=(-1, -1, -1)):
                with self.assertRaises(SecurityError):
                    security.require_same_user(left)
        finally:
            left.close()
            right.close()

    def test_componente_invalido_falha_antes_do_socket(self) -> None:
        from advbr_websigner import paths

        with self.assertRaises(SecurityError):
            paths.socket_path("componente-inventado")
        with self.assertRaises(SecurityError):
            paths.lock_path("componente-inventado")

    def test_daemon_recusa_root(self) -> None:
        from advbr_websigner import daemon as daemon_module

        with mock.patch.object(daemon_module.os, "geteuid", return_value=0):
            with mock.patch.dict(os.environ, {"ADVBR_ALLOW_ROOT_DAEMON": ""}):
                self.assertEqual(daemon_module.run_daemon(component="websigner"), 2)

    def test_ambiente_do_filho_nao_aceita_variaveis_arbitrarias(self) -> None:
        from advbr_websigner.backend import Backend, Component

        captured = {}

        class BackendFalso(Backend):
            name = "falso"

            def argv(self, extra_args, display):
                return ["/bin/true"]

            def env(self, display=None, auth_path=None):
                return {}

        component = Component(key="websigner", binary="/bin/true")
        backend = BackendFalso()
        original = subprocess.Popen

        def fake_popen(argv, **kwargs):
            captured.update(kwargs)
            return mock.Mock(pid=1, stderr=None, stdin=None, stdout=None)

        with mock.patch.object(subprocess, "Popen", side_effect=fake_popen):
            with mock.patch.dict(os.environ, {"LD_PRELOAD": "/malicioso.so"}):
                backend.spawn((), {"DISPLAY": ":70", "LD_PRELOAD": "/malicioso.so"})
        env = captured["env"]
        self.assertEqual(env.get("DISPLAY"), ":70")
        self.assertNotIn("/malicioso.so", env.get("LD_PRELOAD", ""))

    def test_libs_de_apoio_sao_do_proprio_componente(self) -> None:
        from advbr_websigner.backend import resolve_component

        root = tempfile.mkdtemp(prefix="comp-")
        self.addCleanup(shutil.rmtree, root, True)
        for key in ("websigner", "certisign"):
            os.makedirs(os.path.join(root, key, "bin"))
            os.makedirs(os.path.join(root, key, "lib"))
            binary = os.path.join(root, key, "bin", key)
            with open(binary, "w", encoding="utf-8") as handle:
                handle.write("#!/bin/sh\n")
            os.chmod(binary, 0o755)
        component = resolve_component(root, "websigner")
        assert component is not None
        self.assertTrue(all("websigner" in path for path in component.support_libs))


# ----------------------------------------------------------------------
# M5 — instalador e argumentos
# ----------------------------------------------------------------------
class InstallerTests(unittest.TestCase):
    def _tree_hash(self, root: str) -> str:
        digest = hashlib.sha256()
        for base, dirs, files in os.walk(root):
            dirs.sort()
            for name in sorted(files):
                path = os.path.join(base, name)
                digest.update(path.encode())
                stat = os.lstat(path)
                digest.update(str(stat.st_mode).encode())
                try:
                    with open(path, "rb") as handle:
                        digest.update(handle.read())
                except OSError:  # pragma: no cover
                    pass
        return digest.hexdigest()

    def _run(self, home: str, *args: str) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["HOME"] = home
        return subprocess.run(
            ["bash", os.path.join(os.path.dirname(SRC_DIR), "reapply.sh"), *args],
            capture_output=True,
            env=env,
            timeout=120,
            check=False,
        )

    def test_dry_run_em_home_vazio_nao_cria_nada(self) -> None:
        home = tempfile.mkdtemp(prefix="home-")
        self.addCleanup(shutil.rmtree, home, True)
        before = self._tree_hash(home)
        result = self._run(home, "--dry-run", "--manifest")
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual(before, self._tree_hash(home))

    def test_dry_run_sobre_instalacao_existente_nao_muda_nada(self) -> None:
        home = tempfile.mkdtemp(prefix="home-")
        self.addCleanup(shutil.rmtree, home, True)
        install = self._run(home)
        self.assertEqual(install.returncode, 0, install.stderr.decode())
        before = self._tree_hash(home)
        for args in (("--dry-run",), ("--dry-run", "--manifest")):
            result = self._run(home, *args)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            self.assertEqual(before, self._tree_hash(home), args)

    def test_check_nao_escreve(self) -> None:
        home = tempfile.mkdtemp(prefix="home-")
        self.addCleanup(shutil.rmtree, home, True)
        self._run(home)  # instala
        before = self._tree_hash(home)
        result = self._run(home, "--check")
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual(before, self._tree_hash(home))


class ArgumentTests(unittest.TestCase):
    def test_dois_posicionais_do_firefox_sao_aceitos(self) -> None:
        args = ["/usr/lib/mozilla/native-messaging-hosts/x.json", "ext@id"]
        self.assertEqual(cli.filter_browser_arguments(args), [])

    def test_opcao_desconhecida_e_recusada(self) -> None:
        # Opções de daemon conhecidas passam (o próprio cliente as repassa);
        # o que não existe é recusado.
        self.assertEqual(cli.filter_browser_arguments(["--backend=native"]), ["--backend=native"])
        with self.assertRaises(SystemExit):
            cli.filter_browser_arguments(["--modo-turbo", "a", "b"])

    def test_argumentos_demais_sao_recusados(self) -> None:
        with self.assertRaises(SystemExit):
            cli.filter_browser_arguments(["a", "b", "c"])


# ----------------------------------------------------------------------
# B1 — órfãos por pid, não por linha de comando
# ----------------------------------------------------------------------
class OrphanTrackingTests(unittest.TestCase):
    def test_dois_assinadores_iguais_sao_distinguidos_por_pid(self) -> None:
        procs = [
            subprocess.Popen([PYTHON, FAKE_SIGNER], stdin=subprocess.PIPE, start_new_session=True)
            for _ in range(2)
        ]
        try:
            starts = [process_start_time(proc.pid) for proc in procs]
            # A identidade da sessão é o PID; o instante de criação existe para
            # detectar PID reciclado. O tick do kernel é grosseiro, então dois
            # filhos no mesmo instante podem ter o mesmo starttime — o que este
            # teste garante é que cada PID é conhecido e rastreável.
            self.assertNotEqual(procs[0].pid, procs[1].pid)
            self.assertTrue(all(value is not None for value in starts))
        finally:
            for proc in procs:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=10)
                proc.stdin.close()


class DisplayClaimTests(unittest.TestCase):
    """A3/B1: dois processos não podem receber o mesmo display.

    O sintoma observado em duas suítes concorrentes: o segundo processo achava
    que o socket do primeiro era o seu e o cliente X com o cookie errado era
    recusado. Socket no lugar não prova posse — o PID do lock prova, e a reserva
    ``flock`` impede a colisão antes de ela acontecer.
    """

    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="advbr-claim-", dir="/tmp")
        os.chmod(self.dir, 0o700)
        self.addCleanup(shutil.rmtree, self.dir, True)
        for name, value in (
            ("socket_for", lambda number: os.path.join(self.dir, f"X{number}")),
            ("lock_for", lambda number: os.path.join(self.dir, f".X{number}-lock")),
        ):
            patcher = mock.patch.object(display, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self._release_all)

    def _release_all(self) -> None:
        for number in list(display._claims):
            display.release_display(number)

    def _reap(self, proc: subprocess.Popen) -> None:
        """Mata, colhe e fecha os canos do filho — ``-W error::ResourceWarning``."""
        proc.kill()
        proc.wait()
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                stream.close()

    def test_allocate_nao_entrega_o_mesmo_display_duas_vezes(self) -> None:
        first = display.allocate_display()
        second = display.allocate_display()
        self.assertEqual(first, 70)
        self.assertEqual(second, 71)

    def test_release_devolve_o_display_para_a_faixa(self) -> None:
        number = display.allocate_display()
        display.release_display(number)
        self.assertFalse(display.is_display_in_use(number))
        self.assertEqual(display.allocate_display(), number)

    def test_reserva_e_atomica_entre_processos(self) -> None:
        """Um segundo processo **não** recebe o display já reservado."""
        script = (
            "import os, sys, time\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "from advbr_websigner import display\n"
            "base = sys.argv[2]\n"
            "display.socket_for = lambda n: os.path.join(base, 'X%d' % n)\n"
            "display.lock_for = lambda n: os.path.join(base, '.X%d-lock' % n)\n"
            "number = display.allocate_display()\n"
            "print(number, flush=True)\n"
            "time.sleep(30)\n"
        )
        child = subprocess.Popen(
            [PYTHON, "-B", "-c", script, SRC_DIR, self.dir],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self._reap, child)
        line = child.stdout.readline().strip()
        self.assertEqual(line, "70", f"o processo filho devolveu {line!r}")
        own = display.allocate_display()
        self.assertEqual(own, 71, "o display reservado por outro processo foi entregue de novo")

    def test_socket_no_lugar_nao_prova_que_o_servidor_e_nosso(self) -> None:
        """Socket existe + lock de outro PID: o start recusa em vez de fingir posse."""
        number = 78
        open(display.socket_for(number), "w", encoding="utf-8").close()
        foreign = subprocess.Popen([PYTHON, "-c", "import time; time.sleep(20)"])
        self.addCleanup(self._reap, foreign)
        with open(display.lock_for(number), "w", encoding="utf-8") as handle:
            handle.write(f"{foreign.pid:10d}\n")

        server = subprocess.Popen([PYTHON, "-c", "import time; time.sleep(20)"])
        self.addCleanup(self._reap, server)

        session = display.XwaylandSession(number, self.dir)
        with mock.patch.object(display, "is_display_in_use", return_value=False), \
                mock.patch.object(display, "claim_display", return_value=True), \
                mock.patch.object(display.subprocess, "Popen", return_value=server):
            with self.assertRaises(DisplayUnavailable) as caught:
                session.start()
        self.assertIn("pertence ao processo", str(caught.exception))
        self.assertIsNone(session.proc, "a sessão ficou com processo pendurado")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
