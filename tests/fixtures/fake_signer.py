#!/usr/bin/env python3
"""Assinador sintético para testes.

Não assina nada, não fala com token, não pede PIN: implementa apenas o
enquadramento Native Messaging e responde a comandos inofensivos, registrando
cada comando recebido em um arquivo de contagem. É o que permite provar que o
wrapper **não repete** um comando não idempotente.

Variáveis de ambiente:

``ADVBR_FAKE_LOG``
    Arquivo onde cada comando recebido é registrado (uma linha por comando).
``ADVBR_FAKE_MODE``
    ``normal``  responde tudo;
    ``silent``  não responde comandos que não sejam ``getVersion``/``getInfo``;
    ``die``     encerra o processo ao receber comando que não seja de leitura;
    ``slow``    demora ``ADVBR_FAKE_DELAY`` segundos antes de responder a
                comandos que não sejam de leitura;
    ``slowall`` demora também nos comandos de leitura (é o que permite testar
                fila ocupada sem abrir interface).
"""

import json
import os
import struct
import sys
import time

LOG = os.environ.get("ADVBR_FAKE_LOG", "")
MODE = os.environ.get("ADVBR_FAKE_MODE", "normal")
DELAY = float(os.environ.get("ADVBR_FAKE_DELAY", "1.5"))

READ_ONLY = {"getVersion", "getInfo"}


def read_exact(stream, size):
    chunks = bytearray()
    while len(chunks) < size:
        chunk = stream.read(size - len(chunks))
        if not chunk:
            return None
        chunks.extend(chunk)
    return bytes(chunks)


def read_message():
    header = read_exact(sys.stdin.buffer, 4)
    if header is None:
        return None
    (size,) = struct.unpack("<I", header)
    if size == 0:
        return b""
    return read_exact(sys.stdin.buffer, size)


def write_message(payload):
    sys.stdout.buffer.write(struct.pack("<I", len(payload)) + payload)
    sys.stdout.buffer.flush()


def record(command):
    if not LOG:
        return
    try:
        with open(LOG, "a", encoding="utf-8") as handle:
            handle.write(command + "\n")
            handle.flush()
    except OSError:
        pass


def main():
    while True:
        body = read_message()
        if body is None:
            return 0
        try:
            message = json.loads(body.decode("utf-8"))
            command = str(message.get("command", ""))
        except Exception:
            command = "?invalido"
        record(command)

        if MODE == "slowall":
            time.sleep(DELAY)
        if command == "getVersion":
            write_message(json.dumps({"version": "9.9.9-fake"}).encode("utf-8"))
            continue
        if command == "getInfo":
            write_message(json.dumps({"info": "fake"}).encode())
            continue
        if command == "getEnv":
            # Somente leitura e inofensivo: devolve as variáveis de carregamento
            # dinâmico que o processo recebeu. É assim que o teste prova que
            # ``LD_LIBRARY_PATH`` do ambiente não chega ao assinador.
            wanted = ("LD_LIBRARY_PATH", "LD_PRELOAD", "LD_AUDIT", "DISPLAY", "XAUTHORITY")
            payload = {key: os.environ[key] for key in wanted if key in os.environ}
            write_message(json.dumps({"env": payload}).encode("utf-8"))
            continue

        if MODE == "silent":
            time.sleep(30)
            continue
        if MODE == "die":
            sys.stdin.close()
            os._exit(3)
        if MODE == "slow":
            time.sleep(DELAY)
        write_message(json.dumps({"result": command, "ok": True}).encode())


if __name__ == "__main__":
    sys.exit(main())
