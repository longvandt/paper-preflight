"""Load result files into one flat table of keys, so `\\pfnum{main.test.acc}{93.4}` can be looked up.

Supported files:

- JSON (`.json`): nested objects become dotted keys, `{"test": {"acc": 0.934}}` -> `test.acc`. Lists are indexed
  (`runs.0.acc`), and lists of objects with a `name`/`id`/`model`/`method`/`run` field are also keyed by it
  (`runs.ours.acc`). W&B `wandb-summary.json` is a plain JSON object and works as is.
- JSON Lines (`.jsonl`): one record per step. Each numeric field gives `field` (last value), `field.last`,
  `field.max` and `field.min`.
- CSV/TSV (`.csv`, `.tsv`): a two-column `key,value` table; a table with a `step`/`epoch` column (W&B history
  export, TensorBoard "Download CSV") read like JSON Lines; or any other table, keyed by the first column (or the
  `Name` column of a W&B runs export): `ours.acc`.
- TensorBoard event files (`events.out.tfevents.*`): each scalar tag gives `tag`, `tag.last`, `tag.max`, `tag.min`.

Every file's keys sit under a prefix, by default the file name without its extension (`results.json` -> `results`)
or, for event files, the name of the run folder. A key without its prefix also works when it is unique.
"""

from __future__ import annotations

import csv
import difflib
import io
import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from .tfevents import EventFileError, is_event_file, read_scalars
from .values import to_decimal

SUFFIXES = (".json", ".jsonl", ".ndjson", ".csv", ".tsv")
ID_FIELDS = ("name", "id", "model", "method", "run", "run_name", "key", "label", "config", "dataset", "task")
STEP_COLUMNS = ("step", "_step", "global_step", "epoch", "iteration", "iter", "wall time")


@dataclass(frozen=True)
class ResultSpec:
    """A result file or folder the user pointed at."""

    path: Path
    prefix: str | None = None  # None: derive from the file name; "": keys without a prefix
    name: str | None = None  # name to show in messages (the original file name for web uploads)
    origin: str = ""  # where it was declared, e.g. "blindlint.toml" or "main.tex line 4"

    @property
    def display(self) -> str:
        return self.name or str(self.path)


@dataclass
class NumbersSettings:
    results: list[ResultSpec] = field(default_factory=list)
    tolerance: Decimal = Decimal(0)  # extra absolute tolerance on top of rounding
    require_tables: bool = False  # flag untraced table numbers even if the paper uses no \pfnum


@dataclass(frozen=True)
class Entry:
    key: str  # full key, prefix included
    value: Decimal
    file: str  # display name of the source file


@dataclass
class LoadProblem:
    spec: ResultSpec
    message: str


@dataclass
class Registry:
    by_prefix: dict[str, dict[str, Entry]] = field(default_factory=dict)  # prefix -> sub key -> entry
    problems: list[LoadProblem] = field(default_factory=list)
    files: list[str] = field(default_factory=list)

    def __len__(self) -> int:
        return sum(len(v) for v in self.by_prefix.values())

    def entries(self) -> list[Entry]:
        return [e for sub in self.by_prefix.values() for e in sub.values()]

    def lookup(self, key: str) -> tuple[Entry | None, list[Entry]]:
        """Return (entry, []) on a unique match, or (None, candidates) where candidates are ambiguous matches."""
        key = key.strip()
        exact = [e for e in self.entries() if e.key == key]
        if len(exact) == 1:
            return exact[0], []
        if exact:
            return None, exact
        bare = [sub[key] for sub in self.by_prefix.values() if key in sub]
        if len(bare) == 1:
            return bare[0], []
        if bare:
            return None, bare
        low = key.lower()
        folded = [e for e in self.entries() if e.key.lower() == low]
        folded += [e for sub in self.by_prefix.values() for k, e in sub.items() if k.lower() == low and e not in folded]
        if len(folded) == 1:
            return folded[0], []
        if folded:
            return None, folded
        # Last resort: a unique match on the end of a key, so `bert.acc` finds `main.baselines.bert.acc`.
        tail = [e for e in self.entries() if e.key.endswith("." + key)]
        if len(tail) == 1:
            return tail[0], []
        return None, tail

    def suggest(self, key: str, n: int = 3) -> list[str]:
        keys = [e.key for e in self.entries()]
        subs = {k: e.key for sub in self.by_prefix.values() for k, e in sub.items()}
        close = difflib.get_close_matches(key, keys, n=n, cutoff=0.6)
        for k in difflib.get_close_matches(key, list(subs), n=n, cutoff=0.6):
            if subs[k] not in close:
                close.append(subs[k])
        return close[:n]

    def add(self, prefix: str, values: dict[str, Decimal], file: str) -> None:
        base = prefix
        n = 2
        while prefix in self.by_prefix:  # two files called results.json in different folders
            prefix = f"{base}-{n}"
            n += 1
        self.by_prefix[prefix] = {
            k: Entry(f"{prefix}.{k}" if prefix and k else (prefix or k), v, file) for k, v in values.items()
        }
        self.files.append(file)


# ------------------------------------------------------------------------------------------------- loading


def load_registry(specs: list[ResultSpec]) -> Registry:
    reg = Registry()
    seen: set[Path] = set()
    for spec in specs:
        p = spec.path
        try:
            resolved = p.resolve()
        except OSError:
            resolved = p
        if resolved in seen:
            continue
        seen.add(resolved)
        if not p.exists():
            reg.problems.append(LoadProblem(spec, f"result file not found: {spec.display}"))
            continue
        if p.is_dir():
            _load_dir(reg, spec)
            continue
        try:
            values = load_file(p)
        except (OSError, ValueError, EventFileError) as e:
            reg.problems.append(LoadProblem(spec, f"could not read {spec.display}: {e}"))
            continue
        reg.add(spec.prefix if spec.prefix is not None else default_prefix(Path(spec.name or p)), values, spec.display)
    return reg


def _load_dir(reg: Registry, spec: ResultSpec) -> None:
    root = spec.path
    top = spec.prefix if spec.prefix is not None else root.resolve().name
    files = sorted(f for f in root.rglob("*") if f.is_file() and (f.suffix.lower() in SUFFIXES or is_event_file(f)))
    if not files:
        reg.problems.append(LoadProblem(spec, f"no result files (.json, .jsonl, .csv, .tsv, tfevents) in {spec.display}"))
        return
    # Event files of one run folder are merged; other files keep their own name.
    events: dict[Path, dict[str, Decimal]] = {}
    for f in files:
        rel = f.relative_to(root)
        try:
            values = load_file(f)
        except (OSError, ValueError, EventFileError) as e:
            reg.problems.append(LoadProblem(spec, f"could not read {f}: {e}"))
            continue
        if is_event_file(f):
            events.setdefault(rel.parent, {}).update(values)
            continue
        parts = [*rel.parent.parts, f.stem]
        reg.add(".".join(x for x in [top, *parts] if x), values, str(f))
    for folder, values in events.items():
        reg.add(".".join(x for x in [top, *folder.parts] if x), values, str(root / folder))


def default_prefix(p: Path) -> str:
    if is_event_file(p):
        return p.resolve().parent.name if p.parent != Path("") else "events"
    return p.stem


def load_file(path: Path) -> dict[str, Decimal]:
    if is_event_file(path):
        return series_keys(
            {tag: [v for _, v in sorted(points, key=lambda t: t[0])] for tag, points in read_scalars(path).items()}
        )
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    return parse_text(text, path.suffix.lower())


def parse_text(text: str, suffix: str) -> dict[str, Decimal]:
    if suffix == ".json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise ValueError(f"invalid JSON ({e})") from e
        out: dict[str, Decimal] = {}
        flatten(data, "", out)
        return out
    if suffix in (".jsonl", ".ndjson"):
        records = []
        for n, line in enumerate(text.splitlines(), start=1):
            if line.strip():
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError as e:
                    raise ValueError(f"invalid JSON on line {n} ({e})") from e
        return records_keys(records)
    if suffix in (".csv", ".tsv"):
        return parse_csv(text, "\t" if suffix == ".tsv" else None)
    raise ValueError(f"unsupported result file type {suffix!r}")


def flatten(data, prefix: str, out: dict[str, Decimal]) -> None:
    def join(k) -> str:
        k = str(k).strip()
        return f"{prefix}.{k}" if prefix else k

    if isinstance(data, dict):
        for k, v in data.items():
            flatten(v, join(k), out)
    elif isinstance(data, list):
        for i, v in enumerate(data):
            flatten(v, join(i), out)
        if data and all(isinstance(x, dict) for x in data):
            id_field = next(
                (f for f in ID_FIELDS if all(isinstance(x.get(f), (str, int)) and not isinstance(x.get(f), bool) for x in data)),
                None,
            )
            if id_field and len({str(x[id_field]) for x in data}) == len(data):
                for x in data:
                    flatten({k: v for k, v in x.items() if k != id_field}, join(x[id_field]), out)
    else:
        d = to_decimal(data)
        if d is not None and prefix:
            out[prefix] = d


def series_keys(series: dict[str, list]) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    for name, vals in series.items():
        ds = [d for d in (to_decimal(v) for v in vals) if d is not None]
        if not ds:
            continue
        name = name.strip()
        out[name] = ds[-1]
        for agg, d in (("last", ds[-1]), ("max", max(ds)), ("min", min(ds)), ("first", ds[0])):
            out[f"{name}.{agg}" if name else agg] = d
    return out


def records_keys(records: list) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    dicts = [r for r in records if isinstance(r, dict)]
    flat = []
    for r in dicts:
        f: dict[str, Decimal] = {}
        flatten(r, "", f)
        flat.append(f)
    names: list[str] = []
    for f in flat:
        for k in f:
            if k not in names:
                names.append(k)
    out.update(series_keys({k: [f[k] for f in flat if k in f] for k in names if k.lower() not in STEP_COLUMNS}))
    # Records that name themselves (one row per model) are also keyed by that name.
    id_field = next((f for f in ID_FIELDS if dicts and all(isinstance(r.get(f), (str, int)) for r in dicts)), None)
    if id_field and len({str(r[id_field]) for r in dicts}) == len(dicts):
        for r in dicts:
            flatten({k: v for k, v in r.items() if k != id_field}, str(r[id_field]).strip(), out)
    return out


def parse_csv(text: str, delimiter: str | None = None) -> dict[str, Decimal]:
    if delimiter is None:
        first = text.split("\n", 1)[0]
        delimiter = max([",", ";", "\t"], key=first.count)
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delimiter) if any(c.strip() for c in r)]
    if not rows:
        return {}
    header = [h.strip() for h in rows[0]]
    body = rows[1:]
    low = [h.lower() for h in header]
    if low == ["wall time", "step", "value"]:  # TensorBoard "Download CSV"
        return series_keys({"": [r[2] for r in body if len(r) > 2]})
    if any(h in STEP_COLUMNS for h in low):
        cols = {
            h: [r[i] for r in body if i < len(r) and r[i].strip()] for i, h in enumerate(header) if low[i] not in STEP_COLUMNS
        }
        return series_keys(cols)
    if len(header) == 2 and low[0] in ("key", "metric", "name", "field", "variable", "measure"):
        out = {}
        for r in body:
            if len(r) >= 2 and r[0].strip():
                d = to_decimal(r[1])
                if d is not None:
                    out[r[0].strip()] = d
        return out
    id_col = next((i for i, h in enumerate(low) if h in ("name", "run", "run name", "model", "method")), 0)
    out: dict[str, Decimal] = {}
    for n, r in enumerate(body):
        row_id = r[id_col].strip() if id_col < len(r) and r[id_col].strip() else str(n)
        for i, h in enumerate(header):
            if i == id_col or i >= len(r) or not h:
                continue
            d = to_decimal(r[i])
            if d is not None:
                out[f"{row_id}.{h}"] = d
    return out


def describe(reg: Registry) -> list[tuple[str, str, str]]:
    """(key, value, file) rows for `blindlint numbers keys`."""
    return [(e.key, format(e.value, "f"), e.file) for e in sorted(reg.entries(), key=lambda e: e.key)]
