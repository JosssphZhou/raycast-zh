#!/usr/bin/env python3
"""Pre-release privacy, closed-source asset, and credential cleanliness scanner."""

from __future__ import annotations

import argparse
import dataclasses
import json
import re
import subprocess
import sys
from pathlib import Path


MAX_FILE_BYTES = 1_000_000  # 1 MB ceiling prevents bundling proprietary Raycast JS or binaries

FORBIDDEN_EXTENSIONS = {
    ".app",
    ".dmg",
    ".pkg",
    ".zip",
    ".tar",
    ".gz",
    ".7z",
    ".node",
    ".dylib",
    ".framework",
    ".xpc",
    ".provisionprofile",
    ".rayconfig",
    ".car",
    ".icns",
    ".p12",
    ".cer",
    ".pem",
    ".key",
}

BINARY_MAGIC_PREFIXES = (
    (b"\xfe\xed\xfa\xce", "Mach-O 32-bit BE"),
    (b"\xfe\xed\xfa\xcf", "Mach-O 64-bit BE"),
    (b"\xce\xfa\xed\xfe", "Mach-O 32-bit LE"),
    (b"\xcf\xfa\xed\xfe", "Mach-O 64-bit LE"),
    (b"\xca\xfe\xba\xbe", "Mach-O Universal/Fat"),
    (b"\xbe\xba\xfe\xca", "Mach-O Universal/Fat LE"),
    (b"PK\x03\x04", "ZIP archive"),
    (b"\x7fELF", "ELF binary"),
)

TEXT_LEAK_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("hardcoded-macos-home-path", re.compile(r"/Users/[A-Za-z0-9._-]+")),
    ("hardcoded-linux-home-path", re.compile(r"/home/[A-Za-z0-9._-]+")),
    ("hardcoded-windows-home-path", re.compile(r"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+")),
    ("hardcoded-developer-id-cert", re.compile(r"Developer ID Application:\s+[A-Za-z0-9].*\([A-Z0-9]{10}\)")),
    ("hardcoded-apple-dev-cert", re.compile(r"Apple Development:\s+[A-Za-z0-9].*\([A-Z0-9]{10}\)")),
    ("hardcoded-team-id", re.compile(r"TeamIdentifier=[A-Z0-9]{10}\b")),
    ("personal-email", re.compile(r"\b[A-Za-z0-9._%+-]+@(?:gmail|icloud|qq|163|126|outlook|hotmail|yahoo)\.com\b", re.I)),
    ("github-token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("linear-api-key", re.compile(r"\blin_api_[A-Za-z0-9]{20,}\b")),
    ("private-key-header", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("internal-issue-id", re.compile(r"\b(?:TOOL|ESP)-\d{3,}\b")),
]


@dataclasses.dataclass(frozen=True)
class Finding:
    rule: str
    path: str
    line: int | None
    detail: str


def list_target_files(root: Path) -> list[Path]:
    git_dir = root / ".git"
    if git_dir.exists():
        proc = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-co", "--exclude-standard", "-z"],
            capture_output=True,
        )
        if proc.returncode == 0:
            files = []
            for raw in proc.stdout.split(b"\x00"):
                if not raw:
                    continue
                candidate = root / raw.decode("utf-8", errors="surrogateescape")
                if candidate.is_file() or candidate.is_symlink():
                    files.append(candidate)
            return sorted(files)

    result: list[Path] = []
    for path in sorted(root.rglob("*")):
        if ".git" in path.parts or "__pycache__" in path.parts:
            continue
        if path.is_file() or path.is_symlink():
            result.append(path)
    return result


def scan_repository(root: Path, extra_deny_terms: list[str] | None = None) -> list[Finding]:
    resolved_root = root.resolve()
    findings: list[Finding] = []

    extra_patterns = [
        (f"extra-deny:{idx}", re.compile(re.escape(term), re.I))
        for idx, term in enumerate(extra_deny_terms or [])
        if term.strip()
    ]

    for file_path in list_target_files(resolved_root):
        rel = file_path.relative_to(resolved_root).as_posix()

        for part in file_path.relative_to(resolved_root).parts:
            suffix = Path(part).suffix.lower()
            if suffix in FORBIDDEN_EXTENSIONS:
                findings.append(
                    Finding(
                        rule="forbidden-asset-extension",
                        path=rel,
                        line=None,
                        detail=f"Forbidden closed-source or credential extension: {suffix}",
                    )
                )
                break

        if file_path.is_symlink():
            findings.append(
                Finding(
                    rule="unexpected-symlink",
                    path=rel,
                    line=None,
                    detail="Symlinks are disallowed in clean release tree",
                )
            )
            continue

        size = file_path.stat().st_size
        if size > MAX_FILE_BYTES:
            findings.append(
                Finding(
                    rule="file-too-large",
                    path=rel,
                    line=None,
                    detail=f"File size {size:,} bytes exceeds {MAX_FILE_BYTES:,}-byte ceiling",
                )
            )

        raw_bytes = file_path.read_bytes()
        for magic, label in BINARY_MAGIC_PREFIXES:
            if raw_bytes.startswith(magic):
                findings.append(
                    Finding(
                        rule="forbidden-binary-magic",
                        path=rel,
                        line=None,
                        detail=f"Detected binary payload ({label})",
                    )
                )
                break

        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            findings.append(
                Finding(
                    rule="non-utf8-binary-file",
                    path=rel,
                    line=None,
                    detail="File is not valid UTF-8 text",
                )
            )
            continue

        active_rules = [*TEXT_LEAK_RULES, *extra_patterns]
        for lineno, line in enumerate(text.splitlines(), start=1):
            for rule_name, pattern in active_rules:
                if pattern.search(line):
                    findings.append(
                        Finding(
                            rule=rule_name,
                            path=rel,
                            line=lineno,
                            detail=f"Matched forbidden pattern `{rule_name}`",
                        )
                    )

    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit repository for privacy leaks, credentials, and closed-source assets.")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent, help="Repository root to audit")
    parser.add_argument(
        "--extra-deny",
        action="append",
        default=[],
        help="Additional literal term to ban during local pre-release checks (repeatable; never committed to repo)",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON findings")
    args = parser.parse_args(argv)

    findings = scan_repository(args.root, extra_deny_terms=args.extra_deny)
    if args.json:
        print(
            json.dumps(
                {
                    "root": str(args.root.resolve()),
                    "passed": len(findings) == 0,
                    "findingCount": len(findings),
                    "findings": [dataclasses.asdict(item) for item in findings],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        if not findings:
            print(f"AUDIT PASSED: 0 findings in {args.root.resolve()}")
        else:
            print(f"AUDIT FAILED: {len(findings)} finding(s) in {args.root.resolve()}", file=sys.stderr)
            for item in findings:
                loc = f"{item.path}:{item.line}" if item.line is not None else item.path
                print(f"  [{item.rule}] {loc} - {item.detail}", file=sys.stderr)

    return 0 if not findings else 1


if __name__ == "__main__":
    raise SystemExit(main())
