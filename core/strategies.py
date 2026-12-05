"""Strategy enumeration that mirrors service.bat ordering."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

# Short human descriptions. The per-strategy detail line is generated from the
# .bat itself, so it stays correct after a zapret update that changes flags.

_TECHNIQUES = {
    "fake": "фейковый пакет",
    "fakedsplit": "фейковое дробление",
    "hostfakesplit": "подмена SNI",
    "multisplit": "дробление TLS",
    "multidisorder": "перестановка фрагментов",
    "split": "дробление",
    "disorder": "перестановка",
    "syndata": "подстановка в SYN",
    "udplen": "растяжение UDP",
    "quic_upgrade": "изменение версии QUIC",
    "send": "дополнительный пакет",
    "wssize": "подмена размера WebSocket",
    "wssize_compensate": "компенсация WebSocket",
    "wssize_first_retry": "размер первого WebSocket",
}

_FOOLING = {
    "ts": "TCP timestamp",
    "tcp_ts": "TCP timestamp",
    "md5sig": "MD5 signature",
    "tcp_md5": "MD5 signature",
    "badseq": "неверный seq",
    "badsum": "неверная контрольная сумма",
    "tcp_seq": "сдвиг seq",
    "tcp_ack": "сдвиг ACK",
    "hopbyhop": "hop-by-hop",
    "datanoack": "data без ACK",
    "ip_id_zero": "нулевой IP ID",
    "none": "без маскировки",
}

# (name marker, title, what it is for)
_FAMILIES: list[tuple[str, str, str]] = [
    (
        "FAKE TLS AUTO",
        "Фейковый TLS с автогенерацией",
        "Фейковый ClientHello генерируется на лету (rnd, dupsid) с чужим SNI — "
        "против DPI, который проверяет содержимое рукопожатия.",
    ),
    (
        "SIMPLE FAKE",
        "Только фейковый пакет",
        "Без дробления: минимальное вмешательство, если дробление ломает сайты "
        "или мешает играм.",
    ),
    (
        "(EXP)",
        "Экспериментальная",
        "Подмена SNI (hostfakesplit) и агрессивное дробление с маскировкой TTL. "
        "Может помочь там, где обычные варианты не работают.",
    ),
    (
        "(ALT",
        "Вариация с фейком и дроблением",
        "Фейковый пакет плюс дробление с маскировкой TTL или seq — самая большая "
        "группа. ALT4 использует badseq, ALT5 — перестановку фрагментов.",
    ),
    (
        "",
        "Базовая стратегия",
        "Дробление TLS с перекрытием и подмена QUIC/Discord. Самая мягкая — "
        "начинайте проверку с неё.",
    ),
]


def _family(name: str) -> tuple[str, str]:
    upper = name.upper()
    for marker, title, description in _FAMILIES:
        if marker in upper:
            return title, description
    return _FAMILIES[-1][1], _FAMILIES[-1][2]


_SUBSTITUTES = {
    "fake": "первый пакет соединения (TLS/QUIC/UDP)",
    "multisplit": "размер и смещение фрагментов TLS",
    "fakedsplit": "флаги и seq фейкового фрагмента",
    "hostfakesplit": "SNI/host в TLS ClientHello",
    "multidisorder": "порядок фрагментов TLS",
    "disorder": "порядок фрагментов",
    "split": "границу фрагментов",
    "syndata": "данные в TCP SYN",
    "udplen": "длину UDP-пакета",
    "quic_upgrade": "версию QUIC",
    "send": "дополнительный пакет",
    "wssize": "поле размера WebSocket-фрейма",
    "wssize_compensate": "размер следующих WS-фреймов",
    "wssize_first_retry": "размер первого WS-фрейма",
}


@dataclass
class StrategyFacts:
    title: str
    description: str
    techniques: list[str] = field(default_factory=list)
    fooling: list[str] = field(default_factory=list)
    seqovl: list[str] = field(default_factory=list)
    split_pos: list[str] = field(default_factory=list)
    repeats: int = 0
    fake_sni: bool = False

    @property
    def technique_labels(self) -> list[str]:
        return [_TECHNIQUES[item] for item in self.techniques]

    @property
    def fooling_labels(self) -> list[str]:
        return [_FOOLING[item] for item in self.fooling]

    @property
    def substitutes(self) -> list[str]:
        items = [
            _SUBSTITUTES[item]
            for item in self.techniques
            if item in _SUBSTITUTES
        ]
        if self.fake_sni:
            items.append("SNI в фейковом TLS ClientHello")
        return items


def strategy_facts(path: Path) -> StrategyFacts:
    title, description = _family(path.stem)
    facts = StrategyFacts(title=title, description=description)
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return facts

    lua_params: list[str] = []
    for value in re.findall(r"--lua-desync=([^\s^\"]+)", text):
        parts = value.split(":")
        item = parts[0]
        if item in _TECHNIQUES and item not in facts.techniques:
            facts.techniques.append(item)
        lua_params.extend(part for part in parts[1:] if part)

    for value in re.findall(r"--dpi-desync=([a-z0-9,]+)", text):
        for item in value.split(","):
            if item in _TECHNIQUES and item not in facts.techniques:
                facts.techniques.append(item)
    facts.techniques.sort(key=lambda item: list(_TECHNIQUES).index(item))

    def add_fooling(item: str) -> None:
        if item != "none" and item in _FOOLING and item not in facts.fooling:
            facts.fooling.append(item)

    for value in re.findall(r"--dpi-desync-fooling=([a-z0-9,]+)", text):
        for item in value.split(","):
            add_fooling(item)
    for param in lua_params:
        key, _, value = param.partition("=")
        if key in ("tcp_ts", "tcp_ts_up"):
            add_fooling("tcp_ts")
        elif key == "tcp_md5":
            add_fooling("tcp_md5")
        elif key == "ip_id" and value.lower() == "zero":
            add_fooling("ip_id_zero")
        elif key == "tcp_seq" and value not in ("", "0"):
            add_fooling("tcp_seq")
        elif key == "tcp_ack" and value not in ("", "0"):
            add_fooling("tcp_ack")
        elif key in ("badseq", "badsum"):
            add_fooling(key)

    repeats = [
        int(value)
        for value in re.findall(r"(?:--dpi-desync-repeats=|:repeats=)(\d+)", text)
    ]
    facts.repeats = max(repeats) if repeats else 0
    splits = {
        part
        for value in re.findall(r"--dpi-desync-split-pos=([a-z0-9,+-]+)", text)
        for part in value.split(",")
        if part
    }
    for param in lua_params:
        key, _, value = param.partition("=")
        if key == "pos":
            splits.update(part for part in value.split(",") if part)
    facts.split_pos = sorted(splits, key=str.lower)
    facts.seqovl = sorted(
        {
            value
            for value in re.findall(
                r"(?:--dpi-desync-split-seqovl=|:seqovl=)(\d+)", text
            )
        },
        key=int,
    )
    facts.fake_sni = bool(
        re.search(r"--dpi-desync-fake-tls-mod=[^\"\s]*sni=", text)
        or re.search(r"tls_mod=[^:\s\"]*sni=", text)
    )
    return facts


def describe_strategy(path: Path) -> str:
    """Two or three lines: what the strategy is and which tricks it uses."""
    facts = strategy_facts(path)
    detail = "Техника: " + " + ".join(facts.technique_labels)
    if facts.fooling:
        detail += " · маскировка: " + ", ".join(facts.fooling_labels)
    if facts.seqovl:
        detail += " · перекрытие " + "/".join(facts.seqovl)
    if facts.split_pos:
        detail += " · разрез " + "/".join(facts.split_pos)
    if facts.repeats:
        detail += f" · до {facts.repeats} повторов"
    if facts.fake_sni:
        detail += " · авто-SNI"
    return f"{facts.title}\n{facts.description}\n{detail}."


def _sort_key(name: str) -> str:
    # service.bat sorts names after zero-padding every digit group to 8 chars:
    #   general (ALT2).bat -> general (ALT00000002).bat
    return re.sub(r"(\d+)", lambda match: match.group(1).zfill(8), name)


def list_strategies(zapret_dir: str | Path) -> list[Path]:
    folder = Path(zapret_dir)
    strategies = [
        item
        for item in folder.glob("*.bat")
        if item.is_file() and not item.name.lower().startswith("service")
    ]
    return sorted(strategies, key=lambda item: _sort_key(item.name))


def strategy_names(zapret_dir: str | Path) -> list[str]:
    return [item.stem for item in list_strategies(zapret_dir)]


def normalize(name: str | None) -> str:
    if not name:
        return ""
    clean = str(name).strip()
    if clean.lower().endswith(".bat"):
        clean = clean[:-4]
    return clean


def find_strategy_file(zapret_dir: str | Path, name: str) -> Path | None:
    wanted = normalize(name) + ".bat"
    for item in list_strategies(zapret_dir):
        if item.name.lower() == wanted.lower():
            return item
    return None


def strategy_index(zapret_dir: str | Path, name: str) -> int | None:
    """1-based index exactly as printed by service.bat -> "Install Service"."""
    wanted = normalize(name)
    for index, item in enumerate(list_strategies(zapret_dir), start=1):
        if item.stem.lower() == wanted.lower():
            return index
    return None
