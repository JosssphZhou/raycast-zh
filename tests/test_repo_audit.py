"""Tests for the pre-release privacy, credential, and closed-source asset auditor."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
from audit_repo import scan_repository  # noqa: E402


class RepoAuditTests(unittest.TestCase):
    def test_detects_private_paths_certs_emails_internal_ids_and_binaries(self) -> None:
        with tempfile.TemporaryDirectory(prefix="audit-synthetic-") as tmp:
            root = Path(tmp)
            (root / "leak.txt").write_text(
                "\n".join(
                    [
                        "path=" + "/Users/" + "exampleuser/projects/secret",
                        "cert=" + "Developer ID Application: " + "Example Person (ABCDE12345)",
                        "mail=" + "person@" + "gmail.com",
                        "ticket=" + "TOOL-" + "9999",
                        "token=" + "ghp_" + "1234567890abcdefghij1234567890",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            shutil.copyfile("/usr/bin/true", root / "forbidden-binary")
            (root / "bundle.zip").write_bytes(b"PK\x03\x04dummy")

            findings = scan_repository(root, extra_deny_terms=["Example Person"])
            rules = {item.rule for item in findings}
            self.assertIn("hardcoded-macos-home-path", rules)
            self.assertIn("hardcoded-developer-id-cert", rules)
            self.assertIn("personal-email", rules)
            self.assertIn("internal-issue-id", rules)
            self.assertIn("github-token", rules)
            self.assertIn("forbidden-binary-magic", rules)
            self.assertIn("forbidden-asset-extension", rules)
            self.assertIn("extra-deny:0", rules)

    def test_actual_repository_passes_cleanliness_audit(self) -> None:
        findings = scan_repository(REPO_ROOT)
        self.assertEqual(
            findings,
            [],
            f"Expected clean repository with 0 audit findings, got: {findings}",
        )


if __name__ == "__main__":
    unittest.main()
