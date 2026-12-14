"""Summarize modern INSEE establishment stock files without a database."""

import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
import csv
import io
import json
from pathlib import Path
import re
import sys
import zipfile


COMMUNE = "codeCommuneEtablissement"
DIFFUSION = "statutDiffusionEtablissement"
STATUS = "etatAdministratifEtablissement"
NAF_CODE = "activitePrincipaleEtablissement"
NAF_SCHEME = "nomenclatureActivitePrincipaleEtablissement"
COMMUNE_CODE = re.compile(r"(?:[0-9]{5}|2[AB][0-9]{3})")
DEPARTMENT_CODE = re.compile(r"(?:0[1-9]|1[0-9]|2[1-9]|[3-8][0-9]|9[0-5]|2[AB]|9[78][0-9])")
ACTIVITY_CODE = re.compile(r"[0-9]{2}\.?[0-9]{1,2}[A-Z]")
SCHEME_CODE = re.compile(r"[A-Za-z][A-Za-z0-9]{0,23}")
BASE_FIELDS = ("commune_insee",)
ACTIVITY_FIELDS = ("nomenclature", "code_activite")
COUNT_FIELDS = ("actifs", "fermes")


class StockFormatError(ValueError):
    """The input is not a supported Sirene stock."""


@contextmanager
def open_stock(path):
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as stream:
            yield stream
    elif path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive:
            members = [
                member for member in archive.infolist()
                if not member.is_dir() and member.filename.lower().endswith(".csv")
            ]
            if len(members) != 1:
                raise StockFormatError("the ZIP must contain exactly one CSV file")
            with archive.open(members[0]) as source:
                with io.TextIOWrapper(source, encoding="utf-8-sig", newline="") as stream:
                    yield stream
    else:
        raise StockFormatError("expected a UTF-8 CSV or a ZIP containing one CSV")


def stock_rows(stream, fields):
    header_line = stream.readline()
    for delimiter in (",", ";"):
        header = next(csv.reader([header_line], delimiter=delimiter), [])
        header = [column.strip() for column in header]
        if set(fields).issubset(header):
            break
    else:
        raise StockFormatError("expected StockEtablissement columns: " + ", ".join(fields))

    if any(header.count(field) != 1 for field in fields):
        raise StockFormatError("duplicate required column in the CSV header")
    positions = tuple(header.index(field) for field in fields)
    rows = csv.reader(stream, delimiter=delimiter, strict=True)
    for row in rows:
        if not row:
            continue
        if len(row) != len(header):
            raise StockFormatError("unexpected column count on CSV line {}".format(rows.line_num + 1))
        yield tuple(row[position].strip() for position in positions)


def department_of(commune):
    return commune[:3] if commune.startswith(("97", "98")) else commune[:2]


def activity_group(scheme, code):
    # Unavailable values, including the Sirene [ND] marker, share one bucket.
    code = code.upper()
    return (
        scheme if SCHEME_CODE.fullmatch(scheme) else "",
        code if ACTIVITY_CODE.fullmatch(code) else "",
    )


def summarize(path, communes, departments, by_activity):
    """Count fully disseminated establishments in selected territories."""
    fields = (COMMUNE, DIFFUSION, STATUS)
    group_fields = BASE_FIELDS
    if by_activity:
        fields += (NAF_SCHEME, NAF_CODE)
        group_fields += ACTIVITY_FIELDS

    groups = defaultdict(Counter)
    with open_stock(path) as stream:
        for commune, diffusion, status, *activity in stock_rows(stream, fields):
            if diffusion != "O" or status not in {"A", "F"} or not COMMUNE_CODE.fullmatch(commune):
                continue
            if commune not in communes and department_of(commune) not in departments:
                continue
            key = (commune, *activity_group(*activity)) if by_activity else (commune,)
            groups[key][status] += 1

    results = []
    for key, counts in sorted(groups.items()):
        results.append({
            **dict(zip(group_fields, key)),
            "actifs": counts["A"],
            "fermes": counts["F"],
        })
    return group_fields + COUNT_FIELDS, results


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python -m ulysse summarize-stock",
        description="Summarize an INSEE StockEtablissement CSV or ZIP offline.",
    )
    parser.add_argument("stock", type=Path, help="path to a modern StockEtablissement file")
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--commune", metavar="CODE", action="append")
    scope.add_argument("--department", metavar="CODE", action="append")
    parser.add_argument("--by-activity", action="store_true", help="group by activity and nomenclature")
    parser.add_argument("--format", choices=("csv", "json"), default="csv")
    args = parser.parse_args(argv)
    communes = {code.strip().upper() for code in args.commune or ()}
    departments = {code.strip().upper() for code in args.department or ()}
    if any(not COMMUNE_CODE.fullmatch(code) for code in communes):
        parser.error("--commune requires a 5-character INSEE commune code")
    if any(not DEPARTMENT_CODE.fullmatch(code) for code in departments):
        parser.error("--department requires an INSEE department code (e.g. 74, 2A, 971)")
    try:
        fields, rows = summarize(args.stock, communes, departments, args.by_activity)
        if args.format == "json":
            json.dump(rows, sys.stdout, ensure_ascii=False, indent=2)
            sys.stdout.write("\n")
        else:
            writer = csv.DictWriter(sys.stdout, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    except (OSError, EOFError, UnicodeError, csv.Error, StockFormatError, zipfile.BadZipFile) as error:
        parser.exit(2, "ulysse summarize-stock: {}\n".format(error))
    return 0
