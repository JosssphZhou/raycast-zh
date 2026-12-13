"""Isolated regression tests for scripts/install.sh argument forwarding across Bash 3.2 and newer Bash."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALL_SCRIPT = REPO_ROOT / "scripts" / "install.sh"


def _discover_bash_interpreters() -> list[tuple[str, str]]:
    """Return deduplicated (path, version_line) pairs covering system /bin/bash and newer Bash if installed."""
    candidates: list[Path] = [Path("/bin/bash")]
    for extra in (shutil.which("bash"), "/opt/homebrew/bin/bash", "/usr/local/bin/bash"):
        if extra:
            candidates.append(Path(extra))

    found: list[tuple[str, str]] = []
    seen_real: set[Path] = set()
    for candidate in candidates:
        if not (candidate.is_file() and os.access(candidate, os.X_OK)):
            continue
        real = candidate.resolve()
        if real in seen_real:
            continue
        seen_real.add(real)
        ver_proc = subprocess.run([str(candidate), "--version"], capture_output=True, text=True, check=True)
        ver_line = ver_proc.stdout.splitlines()[0] if ver_proc.stdout else "unknown"
        found.append((str(candidate), ver_line))
    return found


class InstallScriptForwardingTests(unittest.TestCase):
    def test_install_script_forwards_empty_and_complex_arguments_across_bash_versions(self) -> None:
        interpreters = _discover_bash_interpreters()
        self.assertTrue(
            any(path == "/bin/bash" for path, _ in interpreters),
            f"Expected macOS system /bin/bash to be available, discovered: {interpreters}",
        )

        with tempfile.TemporaryDirectory(prefix="raycast-zh-install-test-") as tmp:
            root = Path(tmp)
            (root / "scripts").mkdir()
            (root / "bin").mkdir()
            (root / "locales" / "zh-CN").mkdir(parents=True)
            (root / "glob-trap.txt").write_text("must not be expanded\n", encoding="utf-8")

            install_copy = root / "scripts" / "install.sh"
            shutil.copyfile(INSTALL_SCRIPT, install_copy)
            os.chmod(install_copy, 0o755)
            (root / "locales" / "zh-CN" / "manifest.json").write_text("{}\n", encoding="utf-8")

            stub_cli = root / "bin" / "raycast-zh"
            stub_cli.write_text(
                "#!/usr/bin/env python3\n"
                "import json, sys\n"
                "print(json.dumps(sys.argv[1:]))\n",
                encoding="utf-8",
            )
            os.chmod(stub_cli, 0o755)

            cases: list[tuple[str, list[str], list[str]]] = [
                ("no_args", [], ["patch"]),
                ("check_only_no_args", ["--check-only"], ["check"]),
                ("double_dash_empty", ["--"], ["patch"]),
                ("check_only_double_dash_empty", ["--check-only", "--"], ["check"]),
                ("install_option_only", ["--dir", "/tmp/ignored clone dir"], ["patch"]),
                ("single_empty_string_arg", ["--", ""], ["patch", ""]),
                (
                    "patch_preserves_order_spaces_empty_glob_and_option_boundaries",
                    [
                        "--",
                        "--dry-run",
                        "--app",
                        "/tmp/My Raycast App.app",
                        "",
                        "*",
                        "-n",
                        "--sign",
                        "Custom Identity (EXAMPLE)",
                        "--check-only",
                    ],
                    [
                        "patch",
                        "--dry-run",
                        "--app",
                        "/tmp/My Raycast App.app",
                        "",
                        "*",
                        "-n",
                        "--sign",
                        "Custom Identity (EXAMPLE)",
                        "--check-only",
                    ],
                ),
                (
                    "check_only_with_forwarded_spaces_and_empty_arg",
                    ["--check-only", "--", "--app", "/tmp/My Raycast App.app", "", "--json"],
                    ["check", "--app", "/tmp/My Raycast App.app", "", "--json"],
                ),
                (
                    "direct_passthrough_and_double_dash_boundary",
                    [
                        "--dry-run",
                        "--sign",
                        "Custom Name",
                        "--",
                        "--output",
                        "/tmp/Out App.app",
                        "--dir",
                        "/tmp/Not Install Dir",
                    ],
                    [
                        "patch",
                        "--dry-run",
                        "--sign",
                        "Custom Name",
                        "--output",
                        "/tmp/Out App.app",
                        "--dir",
                        "/tmp/Not Install Dir",
                    ],
                ),
            ]

            for bash_path, version_line in interpreters:
                for case_name, cli_args, expected_argv in cases:
                    with self.subTest(bash=bash_path, version=version_line, case=case_name):
                        proc = subprocess.run(
                            [bash_path, str(install_copy), *cli_args],
                            cwd=root,
                            capture_output=True,
                            text=True,
                        )
                        self.assertEqual(
                            proc.returncode,
                            0,
                            f"{bash_path} ({version_line}) failed on {case_name}: stderr={proc.stderr!r}",
                        )
                        self.assertEqual(json.loads(proc.stdout.strip()), expected_argv)


if __name__ == "__main__":
    unittest.main()
