"""
Checks that sites.yml has the shape the Fiji Updater reads.

The updater does not use a YAML library: it reads sites.yml line by line,
expecting this shape (see sc.fiji.updater.site.SiteList in fiji/fiji-updater):

    sites:
      - name: "Some Site"
        id: "SomeSite"
        url: "https://sites.imagej.net/SomeSite/"
        obsolete: true
        description: >-
          Folded Markdown, over
          as many lines as it likes.
        maintainers:
          - "[Somebody](https://imagej.net/people/somebody)"

The updater tolerates more than that, so that one bad entry does not cost
every site the list carries; but what it has to tolerate, it reports to every
user, every time it starts. So this check is stricter than the updater, and
the rule it keeps is: what passes here, every released updater reads without
a message. Released updaters stay in use for years, so this check may only
ever be loosened to what the oldest of them reads silently.

Some refusals are not about the updater at all, but about keeping a
3,000-line file reviewable. Those are marked "(style)" in their messages.

Besides the line-by-line shape, it reads the file with PyYAML too, and
requires both readings to agree, so that a construct the line reader gets
wrong cannot slip through by being valid YAML.

To add a new key: add it to KEYS below. Updaters that do not know a key pass
over it, so a new key never breaks existing clients.

Usage:

    python3 validate-sites.py                 # check sites.yml
    python3 validate-sites.py --cases FILE    # run the shared shape cases

The shape cases (tests/shape-cases.txt) record, for small snippets, both what
the updater does with them and whether this check passes them. The updater's
own tests run the same file, so that the two readings cannot drift apart.
"""

import collections
import re
import sys

import yaml

# Keys an entry may carry, and whether each is required.
KEYS = {
    "name": True,
    "id": True,
    "url": True,
    "obsolete": False,
    "description": True,
    "maintainers": True,
}

ENTRY_INDENT = 2
KEY_INDENT = 4
KEY_VALUE = re.compile(r"([A-Za-z][A-Za-z0-9_-]*):(?: +(.*))?$")
# The escapes the updater understands inside a double-quoted string.
ESCAPES = {'"': '"', "\\": "\\", "/": "/", "n": "\n", "t": "\t"}


def indent(line):
    return len(line) - len(line.lstrip(" "))


def blank(line):
    return line.strip() == ""


def comment(line):
    return line.strip().startswith("#")


def entry_start(line):
    return indent(line) == ENTRY_INDENT and line.startswith("- ", ENTRY_INDENT)


def closing_quote(value):
    """Index just past the closing quote of a leading double-quoted string."""
    j = 1
    while j < len(value):
        if value[j] == "\\":
            j += 2
            continue
        if value[j] == '"':
            return j + 1
        j += 1
    return -1


def strip_comment(value):
    """
    Splits an end-of-line comment off a value, as the updater does.
    Returns (value, whether there was a comment).
    """
    if value is None:
        return None, False
    if value.startswith('"'):
        end = closing_quote(value)
        if end < 0:
            return value, False
        rest = value[end:]
        if blank(rest):
            return value[:end], False
        if re.match(r"\s+#", rest):
            return value[:end], True
        return value, False
    m = re.search(r"(^|\s)#", value)
    if m:
        return value[:m.start()].strip(), True
    return value.strip(), False


def quoted(value):
    """Reads a double-quoted string as the updater does; None if it is not one."""
    if value is None or len(value) < 2 or value[0] != '"' or value[-1] != '"':
        return None
    out = []
    j = 1
    while j < len(value) - 1:
        c = value[j]
        if c == '"':
            return None
        if c == "\\":
            j += 1
            if j >= len(value) - 1 or value[j] not in ESCAPES:
                return None
            out.append(ESCAPES[value[j]])
        else:
            out.append(c)
        j += 1
    return "".join(out)


class Checker:

    def __init__(self, text):
        self.lines = text.split("\n")
        if self.lines and self.lines[-1] == "":
            self.lines.pop()
        self.errors = []

    def error(self, line, message):
        self.errors.append(f"sites.yml, line {line + 1}: {message}")

    def value(self, raw, line):
        """A key's value, refusing an end-of-line comment."""
        value, had_comment = strip_comment(raw)
        if had_comment:
            self.error(line, "end-of-line comment; put comments on a line of "
                             "their own (style)")
        return value

    def skip_comments(self, i):
        while i < len(self.lines) and comment(self.lines[i]):
            i += 1
        return i

    def continues(self, i, report=True):
        """
        Whether the entry continues after line i, and at which line. Comments
        may sit between keys; blank lines may not.
        """
        j = i
        saw_blank = False
        while j < len(self.lines) and (blank(self.lines[j]) or comment(self.lines[j])):
            saw_blank = saw_blank or blank(self.lines[j])
            j += 1
        if j >= len(self.lines) or indent(self.lines[j]) <= ENTRY_INDENT:
            return False, i
        if saw_blank and report:
            self.error(j, "blank line inside an entry; keep each entry's lines "
                          "together (style)")
        return True, j

    def folded(self, i):
        """Reads a '>-' block scalar from line i; returns (text, next line)."""
        lines = self.lines
        block = None
        parts = []
        empties = 0
        previous_more = False
        first = True
        while i < len(lines):
            line = lines[i]
            if blank(line):
                empties += 1
                i += 1
                continue
            n = indent(line)
            if block is None:
                if n <= KEY_INDENT:
                    break
                block = n
            if n < block:
                break
            more = n > block
            if first:
                parts.append("\n" * empties)
                first = False
            elif more or previous_more:
                parts.append("\n" * (empties + 1))
            elif empties:
                parts.append("\n" * empties)
            else:
                parts.append(" ")
            parts.append(line[block:])
            empties = 0
            previous_more = more
            i += 1
        return "".join(parts), i - empties

    def entry(self, i):
        """Reads the entry starting at line i; returns (entry, next line)."""
        lines = self.lines
        start = i
        entry = {}
        line = " " * KEY_INDENT + lines[i][ENTRY_INDENT + 2:]
        while True:
            at = i
            m = KEY_VALUE.match(line[KEY_INDENT:]) if indent(line) == KEY_INDENT else None
            if not m:
                self.error(at, "expected '    key: value', indented by four spaces")
                i += 1
                break
            key = m.group(1)
            value = self.value(m.group(2), at)
            i += 1
            if key not in KEYS:
                self.error(at, f"unknown key '{key}'; known keys are "
                               f"{', '.join(KEYS)} (see validate-sites.py to add one)")
            elif key in entry:
                self.error(at, f"duplicate '{key}'")
            elif key == "obsolete":
                if value not in ("true", "false"):
                    self.error(at, "'obsolete' must be true or false")
                entry[key] = value == "true"
            elif key == "description":
                if value == ">-":
                    text, i = self.folded(i)
                    if not text:
                        self.error(at, "empty description")
                    entry[key] = text
                else:
                    text = quoted(value)
                    if text is None:
                        self.error(at, "a description must be '>-' followed by "
                                       "indented lines")
                    entry[key] = text
            elif key == "maintainers":
                if value:
                    self.error(at, "list the maintainers on the following lines, "
                                   "as '      - \"...\"'")
                items = []
                while True:
                    more, j = self.continues(i, report=False)
                    if not more or indent(lines[j]) <= KEY_INDENT:
                        break
                    self.continues(i)
                    item = lines[j]
                    text = None
                    if indent(item) == KEY_INDENT + 2 and item.startswith("- ", KEY_INDENT + 2):
                        text = quoted(self.value(item[KEY_INDENT + 4:], j))
                    if text is None:
                        self.error(j, "expected '      - \"maintainer\"'")
                    items.append(text)
                    i = j + 1
                if not items:
                    self.error(at, "no maintainers listed")
                entry[key] = items
            else:
                text = quoted(value)
                if text is None:
                    self.error(at, f"'{key}' must be a double-quoted string on one line")
                elif not text:
                    self.error(at, f"'{key}' is empty")
                entry[key] = text
            more, i = self.continues(i)
            if not more:
                break
            line = lines[i]
        for key, required in KEYS.items():
            if required and key not in entry:
                self.error(start, f"entry has no '{key}'")
        return entry, i

    def parse(self):
        lines = self.lines
        for n, line in enumerate(lines):
            if "\t" in line:
                self.error(n, "tab character; indent with spaces")
        entries = []
        i = self.skip_comments(0)
        if i >= len(lines) or not lines[i].startswith("sites:"):
            self.error(i, "the file must begin with 'sites:', after any comments")
            return entries
        if self.value(lines[i][len("sites:"):].strip() or None, i):
            self.error(i, "list the sites on the following lines")
        i += 1
        separated = True
        while i < len(lines):
            if blank(lines[i]):
                separated = True
                i += 1
                continue
            if comment(lines[i]):
                i += 1
                continue
            if not entry_start(lines[i]):
                # Report the first stray line only, then pick up at the next
                # entry, rather than complaining about every line after it.
                self.error(i, "expected a new entry, '  - name: \"...\"'")
                i += 1
                while i < len(lines) and not entry_start(lines[i]):
                    i += 1
                continue
            if not separated:
                self.error(i, "separate entries with a blank line (style)")
            entry, i = self.entry(i)
            entries.append(entry)
            separated = False
        return entries

    def check(self, text):
        entries = self.parse()
        if not entries and not self.errors:
            self.errors.append("no sites listed")

        # Both readings must agree, entry by entry and key by key.
        try:
            parsed = yaml.safe_load(text)
        except yaml.YAMLError as e:
            self.errors.append(f"not valid YAML: {e}")
            parsed = None
        sites = parsed.get("sites") if isinstance(parsed, dict) else None
        if parsed is not None and not isinstance(sites, list):
            self.errors.append("PyYAML finds no 'sites' list")
        elif sites is not None and len(sites) != len(entries):
            self.errors.append(f"PyYAML finds {len(sites)} sites, the "
                               f"updater's reading {len(entries)}")
        elif sites is not None and not self.errors:
            for ours, theirs in zip(entries, sites):
                if ours != theirs:
                    keys = sorted(k for k in set(ours) | set(theirs)
                                  if ours.get(k) != theirs.get(k))
                    self.errors.append(f"site '{ours.get('name')}': PyYAML and "
                                       f"the updater read {', '.join(keys)} differently")

        # The updater keys sites by name and by URL; a duplicate of either
        # would shadow a site.
        for key, norm in (("name", str), ("url", normalized_url), ("id", str)):
            counts = collections.Counter(norm(e[key]) for e in entries if e.get(key))
            for value, n in counts.items():
                if n > 1:
                    self.errors.append(f"duplicate {key}: {value}")
        return entries


def normalized_url(url):
    url = re.sub(r"^http://", "https://", url)
    return url if url.endswith("/") else url + "/"


def check(text):
    """Checks the given sites.yml content; returns (entries, errors)."""
    checker = Checker(text)
    entries = checker.check(text)
    return entries, checker.errors


CASE_HEADER = re.compile(
    r"### updater=(silent|info|warn|error)(?: sites=(\d+))? validator=(pass|fail): (.+)$")


def read_cases(path):
    """Reads the shared shape cases: a list of (header fields, text)."""
    cases = []
    with open(path, encoding="utf-8") as f:
        for line in f.read().split("\n"):
            if line.startswith("### "):
                m = CASE_HEADER.match(line)
                if not m:
                    raise ValueError(f"malformed case header: {line}")
                cases.append([m.groups(), []])
            elif cases:
                cases[-1][1].append(line)
            elif line.strip() and not line.startswith("#"):
                raise ValueError(f"text before the first case: {line}")
    return [(fields, "\n".join(body).strip("\n") + "\n") for fields, body in cases]


def run_cases(path):
    failures = 0
    cases = read_cases(path)
    for (updater, _, validator, title), text in cases:
        if validator == "pass" and updater != "silent":
            print(f"FAIL {title}: the validator may pass only what the "
                  f"updater reads silently, but this case says '{updater}'")
            failures += 1
            continue
        _, errors = check(text)
        passed = not errors
        if passed != (validator == "pass"):
            print(f"FAIL {title}: expected the validator to {validator}"
                  + "".join(f"\n    {e}" for e in errors))
            failures += 1
    print(f"{len(cases) - failures} of {len(cases)} shape cases as expected.")
    return 1 if failures else 0


def main(args):
    if len(args) == 2 and args[0] == "--cases":
        return run_cases(args[1])
    if args:
        print(__doc__)
        return 2
    with open("sites.yml", encoding="utf-8") as f:
        entries, errors = check(f.read())
    if errors:
        print("\n".join(errors))
        print(f"{len(errors)} problem(s) found.")
        return 1
    print(f"sites.yml has the expected shape: {len(entries)} sites.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
