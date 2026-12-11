from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path
from typing import Iterable


def _po_quote(value: str) -> str:
    import json
    return json.dumps(str(value), ensure_ascii=False)


def write_po(entries: dict[tuple[str, str], str]) -> bytes:
    lines = [
        'msgid ""',
        'msgstr ""',
        '"Content-Type: text/plain; charset=UTF-8\\n"',
        '"Content-Transfer-Encoding: 8bit\\n"',
        '"Plural-Forms: nplurals=2; plural=(n != 1);\\n"',
        "",
    ]
    for (domain, msgid), msgstr in sorted(
        entries.items(), key=lambda item: (item[0][0].casefold(), item[0][1].encode("utf-8"))
    ):
        lines.extend((
            f"msgctxt {_po_quote(domain)}",
            f"msgid {_po_quote(msgid)}",
            f"msgstr {_po_quote(msgstr)}",
            "",
        ))
    return ("\n".join(lines)).encode("utf-8")


def read_po(payload: bytes | str) -> dict[tuple[str, str], str]:
    text = payload.decode("utf-8-sig") if isinstance(payload, bytes) else payload
    result: dict[tuple[str, str], str] = {}
    current: dict[str, str] = {}
    active: str | None = None

    def finish() -> None:
        if current.get("msgid") is not None and current.get("msgid") != "":
            result[(current.get("msgctxt", ""), current["msgid"])] = current.get("msgstr", "")

    for raw_line in text.splitlines() + [""]:
        line = raw_line.strip()
        if not line:
            finish()
            current = {}
            active = None
            continue
        if line.startswith("#"):
            continue
        field = None
        value = None
        for candidate in ("msgctxt", "msgid", "msgstr"):
            prefix = candidate + " "
            if line.startswith(prefix):
                field = candidate
                value = line[len(prefix):]
                break
        if field is not None:
            current[field] = ast.literal_eval(value)
            active = field
        elif line.startswith('"') and active is not None:
            current[active] = current.get(active, "") + ast.literal_eval(line)
    return result


def read_po_file(path: Path) -> dict[tuple[str, str], str]:
    return read_po(path.read_bytes())


def domains_from_po(entries: dict[tuple[str, str], str]) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = defaultdict(dict)
    for (domain, msgid), msgstr in entries.items():
        if domain and msgid:
            result[domain.casefold()][msgid] = msgstr
    return dict(result)


def compile_po_by_domain(entries: dict[tuple[str, str], str], mo_writer) -> dict[str, bytes]:
    return {
        domain: mo_writer(messages)
        for domain, messages in domains_from_po(entries).items()
    }


def lookup_translation(entries: dict[tuple[str, str], str], domain: str, msgid: str) -> str | None:
    return entries.get((domain, msgid), entries.get((domain.casefold(), msgid)))
