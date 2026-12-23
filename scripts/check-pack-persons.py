#!/usr/bin/env python3
"""check-pack-persons.py — persons ban guard for Pack repos (SPF/CLAUDE.md §5.4).

A Pack holds what is true for a role in general (role-carrier substitution
test, DP.METHOD.104). Names of concrete people as performers, rosters, who
said what at a meeting, and anyone's contacts do not belong there; many Packs
are public repositories. Pilot decision 2026-12-21, WP-526 Ф20–Ф22.

What it flags:
  * contact   — e-mail addresses (placeholder domains allowed), phone numbers;
  * name      — capitalised Russian personal names from a built-in dictionary
                of common first names and their case forms.

The dictionary deliberately leaves out names that are also common words
(Вера, Надежда, Любовь, Роман, Лев, Слава). A missed name is possible; a
flagged line is a prompt to rewrite it through the role, not proof of a leak.

Allowed on purpose: authors of cited sources and public figures in their
public capacity, fictional personas of scenarios. List such phrases in
`.pack-persons-allow` at the repo root, one per line: `<phrase>  # reason`.
A phrase covers every name inside it on the same line.

Usage:
  check-pack-persons.py [--root DIR] [FILE ...]
      No FILE: scan every *.md / *.yaml / *.yml under DIR (default: cwd).
  check-pack-persons.py --self-test

Exit codes: 0 clean · 1 findings · 2 usage error.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SCAN_SUFFIXES = {".md", ".yaml", ".yml"}
SKIP_DIRS = {".git", ".github", "node_modules", "__pycache__"}
ALLOW_FILE = ".pack-persons-allow"

PLACEHOLDER_MAIL_DOMAINS = (
    "example.com", "example.org", "example.net", "example.ru",
    "users.noreply.github.com", "noreply.anthropic.com", "noreply.github.com",
    "company.com", "example.invalid", "test.local",
)
# Reserved test/local top-level labels (RFC 2606/6761) and systemd unit
# suffixes (getty@tty1.service is a unit name, not an address).
NON_MAIL_DOMAIN_SUFFIXES = (
    ".invalid", ".local", ".localhost", ".test",
    ".service", ".socket", ".timer", ".target", ".mount", ".path",
)
# Mailboxes of a function, not of a person (RFC 2142 role accounts, git SSH
# remotes, no-reply senders of commit trailers). Open repos may name them.
ROLE_MAIL_LOCALS = {
    "git", "noreply", "no-reply", "info", "support", "help", "security",
    "privacy", "abuse", "postmaster", "hostmaster", "webmaster", "hello",
    "contact", "office",
}

# Common first names, nominative. Ambiguous words (Вера, Надежда, Любовь,
# Роман, Лев, Слава, Мир) are excluded on purpose.
FIRST_NAMES = """
Александр Алексей Анатолий Андрей Антон Аркадий Артём Артем Борис Вадим
Валентин Валерий Василий Виктор Виталий Владимир Владислав Вячеслав Геннадий
Георгий Глеб Григорий Даниил Денис Дмитрий Евгений Егор Иван Игорь Илья
Кирилл Константин Леонид Максим Матвей Михаил Никита Николай Олег Павел
Пётр Петр Семён Семен Сергей Станислав Степан Тимофей Фёдор Федор Эдуард
Юрий Ярослав Ильшат Рустам Ринат Тимур Айдар Марат Руслан Азат Ильдар
Александра Алла Алёна Алена Алина Анастасия Анна Антонина Валентина
Валерия Варвара Галина Дарья Диана Екатерина Елена Елизавета Жанна Зоя
Инга Инна Ирина Карина Кира Кристина Ксения Лариса Лидия Людмила Маргарита
Марина Мария Наталья Наталия Нина Оксана Олеся Ольга Полина Светлана
Софья София Тамара Татьяна Ульяна Юлия Яна Эльвира Гульнара
Дима Саша Паша Женя Миша Коля Петя Вася Серёжа Сережа Лёша Леша Ваня Таня
Наташа Света Лена Оля Юля Катя Маша Настя Аня Ира Галя Лёня Толя Костя
Гоша Витя Валера Стас Влад
Церен Тсерен Гиляна Баир Санджи Саглар Бадма Джангар Очир Эрдни Цаган Булгун
""".split()

# Latin transliterations, matched as whole capitalised words.
LATIN_NAMES = set("""
Alexander Aleksandr Alexey Aleksey Andrey Andrei Anatoly Anatoliy Boris Denis
Dmitry Dmitriy Dmitrii Evgeny Evgeniy Igor Ilya Ivan Kirill Konstantin Maxim
Mikhail Nikita Nikolay Oleg Pavel Sergey Sergei Vladimir Yury Yuri Ilshat
Anna Alena Alyona Elena Ekaterina Inga Irina Maria Marina Natalia Natalya
Olga Svetlana Tatiana Tatyana Yulia Tseren Gilyana
""".split())


def case_forms(name: str) -> set[str]:
    """Return the name and its singular case forms."""
    forms = {name}
    if name.endswith(("ий", "ей", "ай", "ой")):
        stem = name[:-1]
        forms |= {stem + e for e in ("я", "ю", "ем", "е", "и")}
    elif name.endswith("ь"):
        stem = name[:-1]
        forms |= {stem + e for e in ("я", "ю", "ем", "е")}
    elif name.endswith("а"):
        stem = name[:-1]
        forms |= {stem + e for e in ("ы", "и", "е", "у", "ой", "ою")}
    elif name.endswith("я"):
        stem = name[:-1]
        forms |= {stem + e for e in ("и", "е", "ю", "ей", "ёй")}
    else:
        forms |= {name + e for e in ("а", "у", "ом", "е", "ым")}
    return forms


NAME_FORMS: dict[str, str] = {}
for _name in FIRST_NAMES:
    for _form in case_forms(_name):
        NAME_FORMS.setdefault(_form, _name)

WORD_RE = re.compile(r"(?<![А-Яа-яЁё])[А-ЯЁ][а-яё]+(?![А-Яа-яЁё])")
# Inside identifiers (repo names, URLs, paths: «DS-Tseren-Brand», «github.com/Tseren…»)
# a Latin name is an address, not a mention of a person.
LATIN_WORD_RE = re.compile(r"(?<![\w./@-])[A-Z][a-z]+(?![\w/@-])")
# A word that mixes Cyrillic and Latin letters (e.g. a name typed in two layouts).
MIXED_RE = re.compile(r"\b(?=\w*[A-Za-z])(?=\w*[А-Яа-яЁё])[A-Za-zА-Яа-яЁё]{3,}\b")
MAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+\.)+[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?<![\w.])(?:\+7|8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]?\d{2}[\s-]?\d{2}(?!\w)")


CYRILLIC_TAIL_RE = re.compile(r"[а-яё]{4,}$")


def looks_like_mixed_name(word: str) -> bool:
    """A two-layout word is a name if its Cyrillic tail ends a known name form
    («Dimитрий» → «итрий» ends «Дмитрий»); plain layout typos are ignored."""
    tail = CYRILLIC_TAIL_RE.search(word)
    return bool(tail) and any(form.endswith(tail.group(0)) for form in NAME_FORMS)


def load_allow(root: Path) -> list[str]:
    path = root / ALLOW_FILE
    if not path.is_file():
        return []
    phrases = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        phrase = raw.split("#", 1)[0].strip()
        if phrase:
            phrases.append(phrase)
    return phrases


def allowed_spans(line: str, allow: list[str]) -> list[tuple[int, int]]:
    spans = []
    for phrase in allow:
        start = line.find(phrase)
        while start != -1:
            spans.append((start, start + len(phrase)))
            start = line.find(phrase, start + 1)
    return spans


def inside(pos: int, spans: list[tuple[int, int]]) -> bool:
    return any(a <= pos < b for a, b in spans)


def scan_line(line: str, allow: list[str]) -> list[tuple[str, str]]:
    """Return (kind, matched text) findings for one line."""
    spans = allowed_spans(line, allow)
    found = []
    for m in MAIL_RE.finditer(line):
        local, domain = (part.lower() for part in m.group(0).split("@", 1))
        if (
            domain.endswith(PLACEHOLDER_MAIL_DOMAINS)
            or domain.endswith(NON_MAIL_DOMAIN_SUFFIXES)
            or local in ROLE_MAIL_LOCALS
            or inside(m.start(), spans)
        ):
            continue
        found.append(("contact", m.group(0)))
    for m in PHONE_RE.finditer(line):
        if not inside(m.start(), spans):
            found.append(("contact", m.group(0)))
    for m in WORD_RE.finditer(line):
        if m.group(0) in NAME_FORMS and not inside(m.start(), spans):
            found.append(("name", m.group(0)))
    for m in LATIN_WORD_RE.finditer(line):
        if m.group(0) in LATIN_NAMES and not inside(m.start(), spans):
            found.append(("name", m.group(0)))
    for m in MIXED_RE.finditer(line):
        if looks_like_mixed_name(m.group(0)) and not inside(m.start(), spans):
            found.append(("mixed-script", m.group(0)))
    return found


def iter_files(root: Path, files: list[str]):
    if files:
        for f in files:
            p = Path(f) if Path(f).is_absolute() else root / f
            if p.suffix in SCAN_SUFFIXES and p.is_file():
                yield p
        return
    for p in sorted(root.rglob("*")):
        if p.suffix in SCAN_SUFFIXES and p.is_file() and not (SKIP_DIRS & set(p.relative_to(root).parts)):
            yield p


def scan(root: Path, files: list[str]) -> int:
    allow = load_allow(root)
    total = 0
    for path in iter_files(root, files):
        text = path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), 1):
            for kind, hit in scan_line(line, allow):
                total += 1
                rel = path.relative_to(root) if root in path.parents else path
                print(f"{rel}:{lineno}: {kind}: {hit}")
    if total:
        print(
            f"\n{total} finding(s). Packs hold what is true for a role, not for a person "
            f"(SPF/CLAUDE.md §5.4): write the role instead of the name, move rosters and "
            f"meeting attributions to the governance repo, never keep contacts. Deliberate "
            f"exceptions (source authors, fictional personas) go to {ALLOW_FILE}.",
            file=sys.stderr,
        )
    return 1 if total else 0


def self_test() -> int:
    cases = [
        ("Выпускающий — Дмитрий Смирнов", [("name", "Дмитрий")]),
        ("ответы Андрея (§16)", [("name", "Андрея")]),
        ("стиль Натальи", [("name", "Натальи")]),
        ("Core team (Дима, Ильшат)", [("name", "Дима"), ("name", "Ильшат")]),
        ("пишите на someone@gmail.com", [("contact", "someone@gmail.com")]),
        ("шаблон user@example.com", []),
        ("Максимальная вовлечённость", []),
        ("вера в результат, Роман Толстого", []),
        ("телефон +7 (912) 345-67-89", [("contact", "+7 (912) 345-67-89")]),
        ("версия 8.912.345.67.89", []),
        ("git commit 26d0c89372965528a8f71a2f", []),
        ("ORY SSO от Andrey", [("name", "Andrey")]),
        ("author: Tseren Tserenov", [("name", "Tseren")]),
        ("Кому: Dimитрий Ляшенко", [("mixed-script", "Dimитрий")]),
        ("наполняет Церен единолично", [("name", "Церен")]),
        ("Бухгалтер (Гиляна)", [("name", "Гиляна")]),
        ("Docker image, LibreChat, MCP", []),
        ("оплата через ЮKassa, Triggerный запуск, valueтест", []),
        ("WP-465, DS-Knowledge-Index-Tseren | DS-Tseren-Brand/style", []),
        ("https://github.com/TserenTserenov/SPF", []),
        ("git clone git@github.com:org/repo.git", []),
        ("systemctl status getty@tty1.service", []),
        ("Co-Authored-By: Codex <noreply@openai.com>", []),
        ("пишите на info@system-school.ru", []),
        ("пример work@company.com и a@b.example.invalid", []),
        ("личный ivan.petrov@yandex.ru", [("contact", "ivan.petrov@yandex.ru")]),
        ("рабочий ts.person@system-school.ru", [("contact", "ts.person@system-school.ru")]),
    ]
    failures = 0
    for line, expected in cases:
        got = scan_line(line, [])
        if sorted(got) != sorted(expected):
            failures += 1
            print(f"FAIL: {line!r}: expected {expected}, got {got}")
    allow_line = "автор FPF — Анатолий Левенчук; встреча с Андреем"
    got = scan_line(allow_line, ["Анатолий Левенчук"])
    if got != [("name", "Андреем")]:
        failures += 1
        print(f"FAIL allow: got {got}")
    print("self-test: ok" if not failures else f"self-test: {failures} failure(s)")
    return 1 if failures else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--root", default=".")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("files", nargs="*")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"not a directory: {root}", file=sys.stderr)
        return 2
    return scan(root, args.files)


if __name__ == "__main__":
    sys.exit(main())
