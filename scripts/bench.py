#!/usr/bin/env python3
"""Benchmark do advbr-websigner — medições reais, com o ambiente declarado.

O que é medido, e com que honestidade:

* **B — spawn nativo**: `python3 -c pass` como referência de criação de
  processo no mesmo kernel.
* **C — websigner nativo real**: o binário proprietário respondendo
  `getVersion` (comando sem token, sem PIN, sem interface), do início ao fim do
  processo. É a prova de que o caminho nativo funciona **e** quanto custa.
* **D — wrapper**: partida fria (lançador → daemon → primeira resposta, com
  assinador sintético) e `getVersion` aquecido pelo mesmo daemon.
* **E — daemon ocioso**: CPU, RSS, threads e descritores depois de responder.
* **F — encerramento**: tempo até o processo sair após `advbr_ctl shutdown`.

Tudo roda com XDG_RUNTIME_DIR/XDG_STATE_HOME temporários. Nenhum PIN é pedido,
nenhum documento é assinado, nenhum dado do titular é lido.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import statistics
import struct
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, "src")
LAUNCHER = os.path.join(REPO, "bin", "advbr-websigner")
FAKE = os.path.join(REPO, "tests", "fixtures", "fake_signer.py")
COMPONENTS = "/usr/lib/advbr/components"
WEBSIGNER = os.path.join(COMPONENTS, "websigner", "bin", "websigner")

sys.path.insert(0, SRC)


def frame(payload: dict) -> bytes:
    body = json.dumps(payload).encode()
    return struct.pack("<I", len(body)) + body


def clean_env(**extra: str) -> dict:
    env = dict(os.environ)
    for key in ("LD_LIBRARY_PATH", "LD_PRELOAD"):
        env.pop(key, None)
    env["PYTHONPATH"] = SRC
    env.update(extra)
    return env


def stats(samples: list) -> dict:
    ordered = sorted(samples)
    return {
        "n": len(ordered),
        "min_ms": round(ordered[0] * 1000, 1),
        "mediana_ms": round(statistics.median(ordered) * 1000, 1),
        "p95_ms": round(ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))] * 1000, 1),
        "max_ms": round(ordered[-1] * 1000, 1),
    }


def time_call(fn, repeats: int) -> dict:
    samples = []
    for _ in range(repeats):
        started = time.perf_counter()
        fn()
        samples.append(time.perf_counter() - started)
    return stats(samples)


def bench_spawn(repeats: int = 20) -> dict:
    def run() -> None:
        subprocess.run([sys.executable, "-c", "pass"], env=clean_env(),
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       check=False)

    run()
    return time_call(run, repeats)


def bench_native_signers(repeats: int = 5) -> dict:
    if not os.path.isfile(WEBSIGNER):
        return {"estado": "componente websigner não instalado"}
    from advbr_websigner.backend import dotnet_environment

    env = clean_env()
    env.update(dotnet_environment())
    payload = frame({"command": "getVersion"})
    answers = []

    def run() -> None:
        proc = subprocess.run([WEBSIGNER], input=payload, capture_output=True,
                              env=env, timeout=120, check=False)
        size = struct.unpack("<I", proc.stdout[:4])[0] if len(proc.stdout) >= 4 else 0
        body = proc.stdout[4 : 4 + size]
        answers.append(body.decode("utf-8", "replace")[:80])

    result = time_call(run, repeats)
    result["respostas_distintas"] = sorted(set(answers))
    return result


class WrapperBench:
    """Daemon real com assinador sintético, em runtime temporário."""

    def __init__(self) -> None:
        self.root = tempfile.mkdtemp(prefix="advbr-bench-")
        self.runtime = os.path.join(self.root, "run")
        os.makedirs(self.runtime, mode=0o700, exist_ok=True)
        self.env = clean_env(
            XDG_RUNTIME_DIR=self.runtime,
            XDG_STATE_HOME=os.path.join(self.root, "state"),
            ADVBR_UI_MODE="direct",
            ADVBR_TEST_MODE="1",
            ADVBR_FAKE_LOG=os.path.join(self.root, "exec.log"),
            ADVBR_LOG_LEVEL="error",
        )
        self.socket = os.path.join(self.runtime, f"advbr-websigner-{os.geteuid()}", "s.sock")

    def cold_start(self) -> None:
        """Um ciclo completo: lançador novo, daemon novo, uma resposta."""
        self.shutdown()
        started = time.perf_counter()
        proc = subprocess.run(
            [sys.executable, LAUNCHER, f"--backend-cmd={sys.executable} {FAKE}"],
            input=frame({"command": "getVersion"}), capture_output=True,
            env=self.env, timeout=120, check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"lançador falhou: {proc.stderr.decode()[:200]}")
        self.cold = time.perf_counter() - started

    def warm(self) -> None:
        proc = subprocess.run(
            [sys.executable, LAUNCHER, f"--backend-cmd={sys.executable} {FAKE}"],
            input=frame({"command": "getVersion"}), capture_output=True,
            env=self.env, timeout=120, check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError("lançador falhou no ciclo aquecido")

    def _ctl(self, action: str, timeout: float = 5.0):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect(self.socket)
        try:
            body = json.dumps({"advbr_ctl": action}).encode()
            sock.sendall(struct.pack("<I", len(body)) + body)
            header = sock.recv(4)
            size = struct.unpack("<I", header)[0]
            data = b""
            while len(data) < size:
                chunk = sock.recv(size - len(data))
                if not chunk:
                    break
                data += chunk
            return json.loads(data)
        finally:
            sock.close()

    def status(self) -> dict:
        return self._ctl("status")

    def idle_cpu(self, seconds: float = 5.0) -> dict:
        pid = self.status()["pid"]
        def sample() -> tuple:
            with open(f"/proc/{pid}/stat", "r", encoding="utf-8") as handle:
                fields = handle.read().split()
            return (int(fields[13]) + int(fields[14]), time.monotonic())

        first = sample()
        time.sleep(seconds)
        second = sample()
        ticks = os.sysconf("SC_CLK_TCK")
        elapsed = second[1] - first[1]
        cpu = (second[0] - first[0]) / ticks / elapsed * 100
        info = self.status()
        return {
            "cpu_percent": round(cpu, 2),
            "rss_kb": info.get("rss_kb"),
            "threads": info.get("threads"),
            "fds": info.get("fds"),
            "amostra_s": round(elapsed, 2),
        }

    def shutdown(self) -> float:
        if not os.path.exists(self.socket):
            return 0.0
        started = time.perf_counter()
        try:
            self._ctl("shutdown")
        except OSError:
            return 0.0
        for _ in range(200):
            if not os.path.exists(self.socket):
                break
            time.sleep(0.01)
        return time.perf_counter() - started

    def close(self) -> None:
        self.shutdown()
        shutil.rmtree(self.root, ignore_errors=True)


def main() -> int:
    print("== ambiente ==")
    print(json.dumps({
        "python": sys.version.split()[0],
        "glibc": subprocess.run(["ldd", "--version"], capture_output=True, text=True)
                    .stdout.splitlines()[0],
        "kde_relevante": {
            "Xwayland": subprocess.run(["Xwayland", "-version"], capture_output=True,
                                        text=True).stderr.splitlines()[0]
                          if shutil.which("Xwayland") else None,
            "componentes": COMPONENTS if os.path.isdir(COMPONENTS) else None,
        },
    }, ensure_ascii=False, indent=2))

    report = {}
    print("\n== B: spawn de processo nativo (referência do SO) ==", flush=True)
    report["B_spawn_python"] = bench_spawn()
    print(json.dumps(report["B_spawn_python"], ensure_ascii=False))

    print("\n== C: websigner nativo respondendo getVersion ==", flush=True)
    report["C_websigner_nativo"] = bench_native_signers()
    print(json.dumps(report["C_websigner_nativo"], ensure_ascii=False, indent=2))

    print("\n== D/E/F: wrapper (assinador sintético) ==", flush=True)
    bench = WrapperBench()
    try:
        cold = []
        for _ in range(5):
            bench.cold_start()
            cold.append(bench.cold)
        report["D_partida_fria"] = stats(cold)
        bench.warm()
        report["D_aquecido_getVersion"] = time_call(bench.warm, 20)
        report["E_daemon_ocioso"] = bench.idle_cpu(5.0)
        report["F_encerramento"] = {"tempo_s": round(bench.shutdown(), 3)}
    finally:
        bench.close()
    for key in ("D_partida_fria", "D_aquecido_getVersion", "E_daemon_ocioso", "F_encerramento"):
        print(key, json.dumps(report[key], ensure_ascii=False))

    print("\n== resumo ==")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    destino = os.path.join(REPO, "docs", "benchmarks.json")
    with open(destino, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    print(f"\nsalvo em {destino}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
