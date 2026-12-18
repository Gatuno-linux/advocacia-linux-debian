"""Diagnóstico sanitizado.

Duas saídas, e nenhuma delas é o stdout do Native Messaging:

* ``stderr`` — sempre, em uma linha, já sanitizado;
* arquivo em ``$XDG_STATE_HOME/advbr-websigner/log/advbr-websigner.log``
  (``0600``, rotação por tamanho com um arquivo antigo), opcional e ligado por
  ``ADVBR_LOG_FILE=1``.

O que nunca é registrado: corpo de mensagem, PIN, conteúdo de certificado,
identificação do titular, caminho de perfil de navegador. Mensagens de exceção
passam por :func:`advbr_websigner.security.sanitize`.
"""

from __future__ import annotations

import os
import sys
import time
from typing import Optional

from .security import sanitize

LEVELS = {"debug": 10, "info": 20, "warn": 30, "warning": 30, "error": 40, "off": 99}

_MAX_LOG_BYTES = 512 * 1024


class Logger:
    """Registrador mínimo, sem dependências e à prova de falha de I/O."""

    def __init__(self, name: str = "advbr-websigner", level: Optional[str] = None) -> None:
        raw = (level or os.environ.get("ADVBR_LOG_LEVEL", "warn")).strip().lower()
        self.name = name
        self.level = LEVELS.get(raw, LEVELS["warn"])
        self._path: Optional[str] = None
        self._file_enabled = os.environ.get("ADVBR_LOG_FILE", "").strip() in ("1", "true", "yes")
        self._warned_file = False

    # -- configuração ---------------------------------------------------
    def use_file(self, path: Optional[str]) -> None:
        """Aponta o log de arquivo para ``path`` (``None`` desliga)."""
        self._path = path
        self._file_enabled = bool(path) and self._file_enabled

    # -- escrita --------------------------------------------------------
    def log(self, level: str, message: str, *args: object) -> None:
        weight = LEVELS.get(level, LEVELS["info"])
        if weight < self.level:
            return
        text = message % args if args else message
        line = "%s %s[%d] %s: %s" % (
            time.strftime("%Y-%m-%dT%H:%M:%S"),
            self.name,
            os.getpid(),
            level.upper(),
            sanitize(text, limit=400),
        )
        self._to_stderr(line)
        self._to_file(line)

    def debug(self, message: str, *args: object) -> None:
        self.log("debug", message, *args)

    def info(self, message: str, *args: object) -> None:
        self.log("info", message, *args)

    def warn(self, message: str, *args: object) -> None:
        self.log("warn", message, *args)

    def error(self, message: str, *args: object) -> None:
        self.log("error", message, *args)

    # -- destinos -------------------------------------------------------
    def _to_stderr(self, line: str) -> None:
        try:
            sys.stderr.write(line + "\n")
            sys.stderr.flush()
        except Exception:  # pragma: no cover - stderr fechado
            pass

    def _to_file(self, line: str) -> None:
        if not self._file_enabled or not self._path:
            return
        try:
            self._rotate_if_needed()
            fd = os.open(
                self._path,
                os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
            try:
                os.write(fd, (line + "\n").encode("utf-8", "replace"))
            finally:
                os.close(fd)
        except Exception:
            # Um log quebrado não pode derrubar o assinador: desliga e avisa uma vez.
            self._file_enabled = False
            if not self._warned_file:
                self._warned_file = True
                self._to_stderr(
                    "%s %s[%d] WARN: log em arquivo desativado (falha de escrita)"
                    % (time.strftime("%Y-%m-%dT%H:%M:%S"), self.name, os.getpid())
                )

    def _rotate_if_needed(self) -> None:
        if not self._path:
            return
        try:
            size = os.stat(self._path).st_size
        except OSError:
            return
        if size > _MAX_LOG_BYTES:
            try:
                os.replace(self._path, self._path + ".1")
            except OSError:
                pass


_DEFAULT: Optional[Logger] = None


def get_logger() -> Logger:
    """Registrador compartilhado do processo."""
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = Logger()
    return _DEFAULT


def reset_logger() -> None:  # pragma: no cover - usado por testes
    global _DEFAULT
    _DEFAULT = None


__all__ = ["Logger", "get_logger", "reset_logger", "LEVELS"]
