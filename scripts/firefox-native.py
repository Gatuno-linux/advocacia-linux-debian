#!/usr/bin/python3 -I
"""Alterna apenas os dois manifestos conhecidos. Sem opção, só mostra o plano."""
import argparse
import json
import os
from pathlib import Path

HOSTS = {"br.com.softplan.webpki": "advbr-websigner",
         "br.com.certisign.websigner": "advbr-certisign"}


def transition(home, system, mode):
    actions = []
    for name, program in HOSTS.items():
        filename = f"{name}.json"
        local = home / ".mozilla/native-messaging-hosts" / filename
        saved = local.with_suffix(".rc2-backup")
        if any(p.is_symlink() for p in (local, saved)) or local.parent.resolve() != local.parent:
            raise ValueError("caminho indireto de manifesto")
        if mode != "restore":
            expected = str(system / "bin" / program)
            manifest = json.loads((system / "lib/mozilla/native-messaging-hosts" / filename).read_text())
            if manifest.get("path") != expected or manifest.get("name") != name or not os.access(expected, os.X_OK):
                raise ValueError("destino de sistema não confirmado")
        src, dest = (saved, local) if mode == "restore" else (local, saved)
        if not src.exists():
            continue
        if dest.exists() or src.stat().st_uid != os.getuid():
            raise ValueError("destino ocupado ou proprietário diferente")
        data = json.loads(src.read_text())
        if data.get("name") != name or data.get("path") != str(home / ".local/bin" / program):
            raise ValueError("manifesto personalizado: revisão manual necessária")
        actions.append((src, dest))
    for src, dest in actions:
        print(src, "→", dest)
        if mode != "plan":
            os.link(src, dest, follow_symlinks=False)
            src.unlink()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    for action in ("apply", "restore"):
        options.add_argument("--" + action, dest="mode", action="store_const", const=action)
    if os.geteuid() == 0:
        parser.error("execute como usuário da sessão")
    transition(Path.home(), Path("/usr"), parser.parse_args().mode or "plan")
