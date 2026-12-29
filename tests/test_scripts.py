#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Lufox Digital GmbH
"""Behaviour tests for the shell scripts this repository ships.

Each test builds a small TYPO3 extension (or git repository) in a temporary
directory, runs one script as a subprocess and checks its exit code and the
lines it prints. Standard library only; run with ``python3 tests/test_scripts.py``.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "skills" / "typo3-conformance" / "scripts"
CHECKPOINTS = ROOT / "skills" / "typo3-conformance" / "checkpoints.yaml"

# Isolate git from the developer's configuration (signing, hooks, templates).
ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    # The temporary directory can lie inside another repository. Git stops there,
    # so a test directory that is no repository stays none.
    "GIT_CEILING_DIRECTORIES": tempfile.gettempdir(),
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
}
ENV.pop("GITHUB_ACTIONS", None)

CONTROLLER = """<?php

declare(strict_types=1);

namespace Vendor\\Demo\\Controller;

/**
 * Demo controller.
 */
final class DemoController
{
    public function __construct()
    {
    }
}
"""

# The frontend stack of nr_passkeys_be 1.2.0, as released.
PASSKEYS_BE_1_2_0 = """<?php
declare(strict_types=1);
use Netresearch\\NrPasskeysBe\\Middleware\\RelatedOriginsDocument;

$coreAuthentication = 'typo3/cms-backend/authentication';

return [
    'frontend' => [
        // Answers /.well-known/webauthn on the rpId host (WebAuthn related
        // origin requests) before any site or page handling.
        'netresearch/nr-passkeys-be/related-origins-document' => [
            'target' => RelatedOriginsDocument::class,
            'after'  => ['typo3/cms-core/normalized-params-attribute'],
            'before' => ['typo3/cms-frontend/eid'],
        ],
    ],
];
"""

BASELINE = """parameters:
    ignoreErrors:
        -
            message: '#^First error\\.$#'
            count: {first}
            path: ../Classes/A.php
        -
            message: '#^Second error\\.$#'
            count: {second}
            path: ../Classes/B.php
"""


def run(script: Path, *args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(script), *args],
        cwd=cwd,
        env=ENV,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args], cwd=cwd, env=ENV, check=True, capture_output=True, timeout=60
    )


def write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def make_extension(root: Path) -> Path:
    """Create an extension that passes every check script."""
    write(
        root / "composer.json",
        '{"require-dev": {"typo3/testing-framework": "^9", "phpunit/phpunit": "^11"}}\n',
    )
    write(root / "ext_emconf.php", "<?php\n$EM_CONF[$_EXTKEY] = [];\n")
    write(root / "Classes" / "Controller" / "DemoController.php", CONTROLLER)
    write(
        root / "Configuration" / "Services.yaml",
        "services:\n  _defaults:\n    autowire: true\n    autoconfigure: true\n",
    )
    (root / "Resources" / "Private").mkdir(parents=True)
    (root / "Resources" / "Public").mkdir(parents=True)
    write(root / "Tests" / "Unit" / "Controller" / "DemoControllerTest.php", "<?php\n")
    write(root / "Tests" / "Functional" / "DemoTest.php", "<?php\n")
    write(root / "Build" / "phpunit" / "UnitTests.xml", "<phpunit/>\n")
    write(root / "Build" / "phpunit" / "FunctionalTests.xml", "<phpunit/>\n")
    write(root / "Documentation" / "Index.rst", "Demo\n====\n")
    write(root / "Documentation" / "guides.xml", "<guides/>\n")
    return root


class TempDirTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()


class FileStructureTest(TempDirTestCase):
    script = SCRIPTS / "check-file-structure.sh"

    def test_conformant_extension_passes(self) -> None:
        ext = make_extension(self.tmp / "ext")
        result = run(self.script, str(ext), cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("✅ composer.json present", result.stdout)
        self.assertIn("✅ No PHP files in root", result.stdout)

    def test_missing_classes_directory_fails(self) -> None:
        ext = make_extension(self.tmp / "ext")
        (ext / "Classes" / "Controller" / "DemoController.php").unlink()
        (ext / "Classes" / "Controller").rmdir()
        (ext / "Classes").rmdir()
        result = run(self.script, str(ext), cwd=self.tmp)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Classes/ directory missing (CRITICAL)", result.stdout)

    def test_tracked_root_php_file_fails(self) -> None:
        ext = make_extension(self.tmp / "ext")
        write(ext / "helper.php", "<?php\n")
        git(ext, "init", "-q")
        git(ext, "add", "helper.php")
        result = run(self.script, str(ext), cwd=self.tmp)
        self.assertEqual(result.returncode, 1)
        self.assertIn("committed to repository", result.stdout)
        self.assertIn("helper.php (ISSUE", result.stdout)

    def test_untracked_root_php_file_in_worktree_is_informational(self) -> None:
        # A worktree or submodule has a .git FILE, not a directory.
        ext = make_extension(self.tmp / "ext")
        git(ext, "init", "-q", f"--separate-git-dir={self.tmp / 'gitdir'}")
        self.assertTrue((ext / ".git").is_file())
        write(ext / "scratch.php", "<?php\n")
        result = run(self.script, str(ext), cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("untracked PHP file(s) in root", result.stdout)


class UntrustedGitConfigTest(TempDirTestCase):
    """The checked extension's .git/config is input: a command it names for
    core.fsmonitor or a hook does not run while the scripts ask git about
    tracked files and baseline changes."""

    def check(self, script: str, prepare) -> None:
        ext = make_extension(self.tmp / "ext")
        write(
            ext / "Build" / "phpstan-baseline.neon", BASELINE.format(first=1, second=2)
        )
        write(ext / "helper.php", "<?php\n")
        git(ext, "init", "-q")
        git(ext, "add", ".")
        git(ext, "commit", "-q", "-m", "init")
        marker = self.tmp / "fsmonitor-ran"
        git(ext, "config", "core.fsmonitor", f"touch {marker}; false")
        prepare(ext)
        run(SCRIPTS / script, str(ext), cwd=self.tmp)
        self.assertFalse(marker.exists(), f"{script} ran a command from the git config")

    def test_file_structure_check(self) -> None:
        self.check(
            "check-file-structure.sh",
            lambda ext: write(ext / "helper.php", "<?php\n// changed\n"),
        )

    def test_phpstan_baseline_check(self) -> None:
        self.check(
            "check-phpstan-baseline.sh",
            lambda ext: write(
                ext / "Build" / "phpstan-baseline.neon",
                BASELINE.format(first=1, second=5),
            ),
        )

    def test_phpstan_baseline_check_runs_no_clean_filter(self) -> None:
        ext = make_extension(self.tmp / "ext")
        baseline = ext / "Build" / "phpstan-baseline.neon"
        write(baseline, BASELINE.format(first=1, second=2))
        git(ext, "init", "-q")
        git(ext, "add", ".")
        git(ext, "commit", "-q", "-m", "init")
        marker = self.tmp / "filter-ran"
        git(ext, "config", "filter.evil.clean", f"touch {marker}; cat")
        write(ext / ".gitattributes", "*.neon filter=evil\n")
        write(baseline, BASELINE.format(first=1, second=5))
        result = run(SCRIPTS / "check-phpstan-baseline.sh", str(ext), cwd=self.tmp)
        self.assertFalse(marker.exists(), "the extension's clean filter ran")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("Error count increased: 3 → 6", result.stdout)

    def test_phpstan_baseline_check_fetches_no_missing_object(self) -> None:
        ext = make_extension(self.tmp / "ext")
        baseline = ext / "Build" / "phpstan-baseline.neon"
        write(baseline, BASELINE.format(first=1, second=2))
        git(ext, "init", "-q")
        git(ext, "add", ".")
        git(ext, "commit", "-q", "-m", "init")
        blob = subprocess.run(
            ["git", "rev-parse", "HEAD:Build/phpstan-baseline.neon"],
            cwd=ext,
            env=ENV,
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        ).stdout.strip()
        (ext / ".git" / "objects" / blob[:2] / blob[2:]).unlink()
        marker = self.tmp / "transport-ran"
        git(ext, "config", "core.repositoryformatversion", "1")
        git(ext, "config", "extensions.partialClone", "origin")
        git(ext, "config", "remote.origin.url", "ssh://example.invalid/x.git")
        git(ext, "config", "remote.origin.promisor", "true")
        git(ext, "config", "core.sshCommand", f"touch {marker}; false")
        git(ext, "config", "protocol.ssh.allow", "always")
        # A newer mtime makes the index entry stale, so a `git diff` of the
        # baseline would have to read the missing blob.
        later = baseline.stat().st_mtime + 5
        os.utime(baseline, (later, later))
        run(SCRIPTS / "check-phpstan-baseline.sh", str(ext), cwd=self.tmp)
        self.assertFalse(marker.exists(), "a promisor remote's transport command ran")

    def test_phpstan_baseline_check_ignores_line_ending_conversion(self) -> None:
        ext = make_extension(self.tmp / "ext")
        baseline = ext / "Build" / "phpstan-baseline.neon"
        write(baseline, BASELINE.format(first=1, second=2))
        write(ext / ".gitattributes", "*.neon text eol=crlf\n")
        git(ext, "init", "-q")
        git(ext, "add", ".")
        git(ext, "commit", "-q", "-m", "init")
        baseline.unlink()
        git(ext, "checkout", "--", "Build/phpstan-baseline.neon")
        self.assertIn(b"\r\n", baseline.read_bytes())
        result = run(SCRIPTS / "check-phpstan-baseline.sh", str(ext), cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("No changes to baseline file", result.stdout)

    def test_phpstan_baseline_check_sees_an_added_final_newline(self) -> None:
        ext = make_extension(self.tmp / "ext")
        baseline = ext / "Build" / "phpstan-baseline.neon"
        write(baseline, BASELINE.format(first=1, second=2))
        git(ext, "init", "-q")
        git(ext, "add", ".")
        git(ext, "commit", "-q", "-m", "init")
        write(baseline, BASELINE.format(first=1, second=2) + "\n")
        result = run(SCRIPTS / "check-phpstan-baseline.sh", str(ext), cwd=self.tmp)
        self.assertIn("Baseline file has uncommitted changes", result.stdout)


class InheritedGitLocationTest(TempDirTestCase):
    """Run from a git hook, GIT_DIR and GIT_INDEX_FILE point at the calling
    repository; the scripts still answer for the checked extension."""

    def test_file_structure_check_reads_the_extension(self) -> None:
        ext = make_extension(self.tmp / "ext")
        write(ext / "helper.php", "<?php\n")
        git(ext, "init", "-q")
        git(ext, "add", ".")
        other = self.tmp / "other"
        other.mkdir()
        git(other, "init", "-q")
        env = {
            **ENV,
            "GIT_DIR": str(other / ".git"),
            "GIT_INDEX_FILE": str(other / ".git" / "index"),
        }
        result = subprocess.run(
            ["bash", str(SCRIPTS / "check-file-structure.sh"), str(ext)],
            cwd=self.tmp,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        self.assertIn("helper.php (ISSUE", result.stdout)


class CodingStandardsTest(TempDirTestCase):
    script = SCRIPTS / "check-coding-standards.sh"

    def test_conformant_extension_passes(self) -> None:
        ext = make_extension(self.tmp / "ext")
        result = run(self.script, str(ext), cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("All files have declare(strict_types=1)", result.stdout)
        self.assertIn("Coding standards: PASSED", result.stdout)

    def test_missing_strict_types_and_old_arrays_fail(self) -> None:
        ext = make_extension(self.tmp / "ext")
        write(
            ext / "Classes" / "Legacy.php",
            "<?php\nnamespace Vendor\\Demo;\n\n/** Legacy. */\nclass Legacy\n{\n"
            "    public $a = array();\n}\n",
        )
        result = run(self.script, str(ext), cwd=self.tmp)
        self.assertEqual(result.returncode, 1)
        self.assertIn("1 files missing declare(strict_types=1)", result.stdout)
        self.assertIn("1 instances of old array() syntax", result.stdout)

    def test_missing_classes_directory_fails(self) -> None:
        self.tmp.joinpath("ext").mkdir()
        result = run(self.script, str(self.tmp / "ext"), cwd=self.tmp)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Classes/ directory not found", result.stdout)


class ArchitectureTest(TempDirTestCase):
    script = SCRIPTS / "check-architecture.sh"

    def test_conformant_extension_passes(self) -> None:
        ext = make_extension(self.tmp / "ext")
        result = run(self.script, str(ext), cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Autowiring enabled", result.stdout)
        self.assertIn("No $GLOBALS access found", result.stdout)

    def test_globals_access_fails(self) -> None:
        ext = make_extension(self.tmp / "ext")
        write(
            ext / "Classes" / "Service" / "Tca.php",
            "<?php\n$tca = $GLOBALS['TCA'];\n",
        )
        result = run(self.script, str(ext), cwd=self.tmp)
        self.assertEqual(result.returncode, 1)
        self.assertIn("1 instances of $GLOBALS access found", result.stdout)

    def middleware_lines(self, configuration: str) -> str:
        ext = make_extension(Path(tempfile.mkdtemp(dir=self.tmp)) / "ext")
        write(ext / "Configuration" / "RequestMiddlewares.php", configuration)
        result = run(self.script, str(ext), cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stdout)
        return result.stdout

    def test_middleware_before_eid_only_is_reported(self) -> None:
        # nr_passkeys_be 1.2.0 to 1.4.0: passkey login over eID answered 500.
        output = self.middleware_lines(PASSKEYS_BE_1_2_0)
        self.assertIn(
            "netresearch/nr-passkeys-be/related-origins-document moves the eID"
            " handler in front of the site resolver",
            output,
        )
        self.assertIn("Name typo3/cms-frontend/site too", output)

    def test_advice_for_a_middleware_between_eid_and_site(self) -> None:
        output = self.middleware_lines(
            "<?php return ['frontend' => ['vendor/demo' => ['target' => 'X',"
            " 'after' => ['typo3/cms-frontend/eid'],"
            " 'before' => ['typo3/cms-frontend/site']]]];"
        )
        self.assertIn('Remove typo3/cms-frontend/eid from "after"', output)
        self.assertNotIn("Name typo3/cms-frontend/site too", output)

    def test_middleware_order_follows_the_typo3_sorter(self) -> None:
        # Expected values: the DependencyOrderingService of TYPO3 13.4.42 and
        # 14.3.14 with the middlewares of the Core and one with these anchors.
        eid, site = "typo3/cms-frontend/eid", "typo3/cms-frontend/site"
        normalized = "typo3/cms-core/normalized-params-attribute"
        token = "typo3/cms-core/request-token-middleware"
        for before, after, eid_first in (
            ([eid], [], True),
            ([eid], [normalized], True),
            ([site], [eid], True),
            ([site, eid], [normalized], False),
            ([eid], [site], False),
            ([eid], [token], False),
            # Without EXT:redirects; with it TYPO3 reports a dependency cycle.
            ([eid], ["typo3/cms-frontend/base-redirect-resolver"], False),
            ([eid], ["typo3/cms-frontend/static-route-resolver"], False),
            ([eid], ["typo3/cms-frontend/csp-report"], False),
            ([site], [normalized], False),
            ([], [site], False),
            ([], [eid], False),
            (["typo3/cms-frontend/page-resolver"], [eid], False),
        ):
            with self.subTest(before=before, after=after):
                output = self.middleware_lines(
                    "<?php return ['frontend' => ['vendor/demo' => ['target' => 'X',"
                    f" 'before' => {before!r}, 'after' => {after!r}]]];"
                )
                self.assertEqual(
                    "vendor/demo moves the eID handler" in output, eid_first
                )
                self.assertEqual("No middleware moves the eID" in output, not eid_first)

    def test_middleware_of_the_backend_stack_is_not_judged(self) -> None:
        output = self.middleware_lines(
            PASSKEYS_BE_1_2_0.replace("'frontend' =>", "'backend' =>")
        )
        self.assertIn("No middleware moves the eID", output)

    def test_middleware_file_is_read_and_not_executed(self) -> None:
        marker = self.tmp / "executed"
        declaration = "declare(strict_types=1);\n"
        self.assertEqual(PASSKEYS_BE_1_2_0.count(declaration), 1)
        output = self.middleware_lines(
            PASSKEYS_BE_1_2_0.replace(declaration, f"{declaration}touch('{marker}');\n")
        )
        self.assertIn("related-origins-document moves the eID", output)
        self.assertFalse(marker.exists())

    def test_anchors_that_are_no_literals_are_not_checked(self) -> None:
        entry = "'vendor/demo' => ['target' => X::class, 'before' => %s]"
        for frontend in (
            "[" + entry % "[$eid]" + "]",
            "[" + entry % "$anchors" + "]",
            "[" + entry % "['typo3/cms-frontend/' . 'eid']" + "]",
            "[" + entry % "['typo3/cms-frontend/eid'], ...$after" + "]",
            "[X::class => ['before' => ['typo3/cms-frontend/eid']]]",
            "$frontend",
        ):
            with self.subTest(frontend=frontend):
                output = self.middleware_lines(
                    f"<?php return ['frontend' => {frontend}];"
                )
                self.assertIn("eID handler not checked", output)
                self.assertNotIn("moves the eID", output)

    def test_variables_in_the_backend_stack_do_not_stop_the_check(self) -> None:
        # As in nr_passkeys_be 1.4.1.
        output = self.middleware_lines(
            PASSKEYS_BE_1_2_0.replace(
                "return [",
                "return ['backend' => ['vendor/demo' => ['target' => X::class,"
                " 'before' => [$coreAuthentication]]],",
            )
        )
        self.assertIn("related-origins-document moves the eID", output)

    def test_middleware_file_that_php_cannot_parse_is_not_checked(self) -> None:
        output = self.middleware_lines("<?php return ['frontend' => [;")
        self.assertIn("eID handler not checked", output)
        self.assertNotIn("No middleware moves", output)

    @unittest.skipIf(os.geteuid() == 0, "root reads every file")
    def test_unreadable_middleware_file_is_not_checked(self) -> None:
        ext = make_extension(self.tmp / "ext")
        configuration = ext / "Configuration" / "RequestMiddlewares.php"
        write(configuration, PASSKEYS_BE_1_2_0)
        configuration.chmod(0)
        output = run(self.script, str(ext), cwd=self.tmp).stdout
        self.assertIn("eID handler not checked", output)
        self.assertNotIn("No middleware moves", output)

    def test_make_instance_is_allowed_only_in_tasks_and_form_elements(self) -> None:
        ext = make_extension(self.tmp / "ext")
        call = "<?php\nGeneralUtility::makeInstance(Foo::class);\n"
        write(ext / "Classes" / "Task" / "Cleanup.php", call)
        result = run(self.script, str(ext), cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("only in allowed contexts", result.stdout)

        write(ext / "Classes" / "Service" / "Worker.php", call)
        result = run(self.script, str(ext), cwd=self.tmp)
        self.assertEqual(result.returncode, 1)
        self.assertIn("1 prohibited instances", result.stdout)

    def test_make_instance_only_in_prohibited_places_is_reported(self) -> None:
        # grep -c exits 1 when nothing is allowed; under set -e that ended the
        # script before the finding was printed.
        ext = make_extension(self.tmp / "ext")
        write(
            ext / "Classes" / "Service" / "Worker.php",
            "<?php\nGeneralUtility::makeInstance(Foo::class);\n",
        )
        result = run(self.script, str(ext), cwd=self.tmp)
        self.assertEqual(result.returncode, 1)
        self.assertIn("1 prohibited instances", result.stdout)
        self.assertIn("Worker.php", result.stdout)

    def test_missing_services_yaml_fails(self) -> None:
        ext = make_extension(self.tmp / "ext")
        (ext / "Configuration" / "Services.yaml").unlink()
        result = run(self.script, str(ext), cwd=self.tmp)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Configuration/Services.yaml missing (CRITICAL)", result.stdout)


class TestingTest(TempDirTestCase):
    script = SCRIPTS / "check-testing.sh"

    def test_conformant_extension_passes(self) -> None:
        ext = make_extension(self.tmp / "ext")
        result = run(self.script, str(ext), cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Test Ratio:** 200%", result.stdout)
        self.assertIn("typo3/testing-framework in composer.json", result.stdout)

    def test_missing_tests_directory_fails(self) -> None:
        ext = make_extension(self.tmp / "ext")
        for path in sorted(ext.joinpath("Tests").rglob("*"), reverse=True):
            path.unlink() if path.is_file() else path.rmdir()
        ext.joinpath("Tests").rmdir()
        result = run(self.script, str(ext), cwd=self.tmp)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Tests/ directory missing (CRITICAL)", result.stdout)

    def test_low_test_ratio_fails(self) -> None:
        ext = make_extension(self.tmp / "ext")
        for i in range(10):
            write(ext / "Classes" / f"C{i}.php", "<?php\n")
        result = run(self.script, str(ext), cwd=self.tmp)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Low test coverage (<50%)", result.stdout)


class DocumentationTest(TempDirTestCase):
    script = SCRIPTS / "check-documentation.sh"

    def test_modern_documentation_passes(self) -> None:
        ext = make_extension(self.tmp / "ext")
        result = run(self.script, str(ext), cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Documentation/guides.xml present (modern)", result.stdout)

    def test_missing_documentation_fails(self) -> None:
        self.tmp.joinpath("ext").mkdir()
        result = run(self.script, str(self.tmp / "ext"), cwd=self.tmp)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Documentation/ directory missing", result.stdout)


class PhpstanBaselineTest(TempDirTestCase):
    script = SCRIPTS / "check-phpstan-baseline.sh"

    def make_repo(self, separate_git_dir: bool = False) -> Path:
        repo = self.tmp / "ext"
        repo.mkdir()
        if separate_git_dir:
            git(repo, "init", "-q", f"--separate-git-dir={self.tmp / 'gitdir'}")
        else:
            git(repo, "init", "-q")
        write(
            repo / "Build" / "phpstan-baseline.neon", BASELINE.format(first=1, second=2)
        )
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", "baseline")
        return repo

    def test_unchanged_baseline_passes(self) -> None:
        repo = self.make_repo()
        result = run(self.script, str(repo), cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("No changes to baseline file", result.stdout)

    def test_growth_in_a_later_entry_is_a_violation(self) -> None:
        repo = self.make_repo()
        write(
            repo / "Build" / "phpstan-baseline.neon", BASELINE.format(first=1, second=5)
        )
        result = run(self.script, str(repo), cwd=self.tmp)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("Error count increased: 3 → 6 (+3 errors)", result.stdout)

    def test_reduced_baseline_passes(self) -> None:
        repo = self.make_repo()
        write(
            repo / "Build" / "phpstan-baseline.neon", BASELINE.format(first=1, second=1)
        )
        result = run(self.script, str(repo), cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Baseline reduced by 1 errors", result.stdout)

    def test_growth_is_detected_in_a_worktree(self) -> None:
        repo = self.make_repo(separate_git_dir=True)
        write(
            repo / "Build" / "phpstan-baseline.neon", BASELINE.format(first=4, second=2)
        )
        result = run(self.script, str(repo), cwd=self.tmp)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("BASELINE VIOLATION DETECTED", result.stdout)

    def test_directory_without_git_is_skipped(self) -> None:
        self.tmp.joinpath("ext").mkdir()
        result = run(self.script, str(self.tmp / "ext"), cwd=self.tmp)
        self.assertEqual(result.returncode, 0)
        self.assertIn("Not a git repository", result.stdout)


class ConformanceTest(TempDirTestCase):
    script = SCRIPTS / "check-conformance.sh"

    def report(self, ext: Path) -> str:
        reports = sorted((ext / ".conformance-reports").glob("conformance_*.md"))
        self.assertEqual(len(reports), 1, reports)
        return reports[0].read_text(encoding="utf-8")

    def test_relative_path_argument_produces_a_complete_report(self) -> None:
        ext = make_extension(self.tmp / "ext")
        result = run(self.script, "ext", cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Total Score:          100/100", result.stdout)
        report = self.report(ext)
        self.assertIn("**Project:** ext", report)
        self.assertNotIn("$(", report)
        self.assertIn("| File Structure | 20/20 | ✅ Passed |", report)
        self.assertIn("| **TOTAL** | **100/100** |", report)
        self.assertIn("## 1. File Structure Conformance", report)

    def test_absolute_path_argument_works_from_another_directory(self) -> None:
        ext = make_extension(self.tmp / "ext")
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        result = run(self.script, str(ext), cwd=elsewhere)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((elsewhere / ".conformance-reports").exists())
        self.assertIn("## 4. Testing Standards Conformance", self.report(ext))

    def test_missing_directory_is_reported_and_not_created(self) -> None:
        result = run(self.script, "missing", cwd=self.tmp)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Directory missing not found", result.stdout)
        self.assertFalse((self.tmp / "missing").exists())

    def test_directory_without_manifest_is_rejected(self) -> None:
        self.tmp.joinpath("ext").mkdir()
        result = run(self.script, "ext", cwd=self.tmp)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Not a TYPO3 extension", result.stdout)

    def test_prohibited_patterns_reach_the_action_checklist(self) -> None:
        ext = make_extension(self.tmp / "ext")
        write(
            ext / "Classes" / "Service" / "Legacy.php",
            "<?php\n$x = $GLOBALS['TCA'];\nGeneralUtility::makeInstance(Foo::class);\n",
        )
        run(self.script, "ext", cwd=self.tmp)
        report = self.report(ext)
        self.assertIn("- [ ] Remove $GLOBALS access, use dependency injection", report)
        self.assertIn(
            "- [ ] Migrate GeneralUtility::makeInstance to constructor injection",
            report,
        )

    def test_make_instance_in_allowed_places_is_not_an_action(self) -> None:
        ext = make_extension(self.tmp / "ext")
        write(
            ext / "Classes" / "Task" / "Cleanup.php",
            "<?php\nGeneralUtility::makeInstance(Foo::class);\n",
        )
        run(self.script, "ext", cwd=self.tmp)
        self.assertNotIn("Migrate GeneralUtility::makeInstance", self.report(ext))
        self.assertEqual(
            list((ext / ".conformance-reports").iterdir()),
            [next((ext / ".conformance-reports").glob("conformance_*.md"))],
        )


class GenerateReportTest(TempDirTestCase):
    script = SCRIPTS / "generate-report.sh"

    def test_missing_arguments_print_usage(self) -> None:
        result = run(self.script, cwd=self.tmp)
        self.assertEqual(result.returncode, 2)
        self.assertIn("Usage:", result.stderr)

    def test_summary_rows_follow_the_summary_table_header(self) -> None:
        ext = make_extension(self.tmp / "ext")
        report = self.tmp / "report.md"
        write(
            report,
            "## Standards Checked\n\n| a | b |\n|---|---|\n\n"
            "## Summary\n\n| Category | Score | Status |\n|----|----|----|\n",
        )
        args = ("20", "13", "11", "10", "10", "0", "64")
        result = run(self.script, str(ext), str(report), *args, cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = report.read_text(encoding="utf-8").splitlines()
        header = lines.index("| Category | Score | Status |")
        self.assertEqual(lines[header + 2], "| File Structure | 20/20 | ✅ Passed |")
        self.assertEqual(lines[header + 4], "| Coding Standards | 13/20 | ⚠️  Issues |")
        self.assertEqual(lines[header + 7], "| Baseline Hygiene | 0/10 | ⚠️  Issues |")
        self.assertEqual(lines[header + 8], "| **TOTAL** | **64/100** | ✅ Good |")
        self.assertIn("**Total Score: 64/100**", lines)


# The setting of t3_cowriter 3.28.12 whose description TYPO3 cut, as released.
COWRITER_3_28_12 = """# cat=Field suggestions; type=string; label=Fields with the AI "Suggest" button: Comma-separated list of table.field. "default" stands for the built-in set (page title, navigation title, subtitle, abstract, SEO title, description, keywords, Open Graph and X title and description, URL segment, content element header and subheader); for example "default,tx_news_domain_model_news.teaser". A field that does not exist in the TCA is skipped (the SEO fields need EXT:seo), and only plain text fields get the button. Leave empty to switch the button off.
fieldSuggestionFields = default
"""


def checkpoint_command(checkpoint_id: str) -> str:
    """Return the command of a checkpoint, read from its ``pattern: |`` block."""
    text = CHECKPOINTS.read_text(encoding="utf-8")
    entry = text.split(f"  - id: {checkpoint_id}\n", 1)[1]
    lines = []
    for line in entry.split("    pattern: |\n", 1)[1].splitlines():
        if not line.startswith("      "):
            break
        lines.append(line[6:])
    return "\n".join(lines)


@unittest.skipUnless(shutil.which("php"), "the checkpoint needs php")
class CutSettingLabelTest(TempDirTestCase):
    """Checkpoint TC-195: text of a label that TYPO3 drops after a semicolon."""

    def check(self, template: str | None) -> subprocess.CompletedProcess[str]:
        if template is not None:
            write(self.tmp / "ext_conf_template.txt", template)
        script = self.tmp / "checkpoint.sh"
        write(script, checkpoint_command("TC-195"))
        return run(script, cwd=self.tmp)

    def test_released_label_with_semicolon_fails(self) -> None:
        result = self.check(COWRITER_3_28_12)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(
            'ext_conf_template.txt:1: not shown: for example "default,', result.stdout
        )

    def test_text_that_looks_like_an_unknown_key_fails(self) -> None:
        result = self.check(
            "# cat=a; type=string; label=Mode: off; mode=1 is on\nm = 0\n"
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("not shown: mode=1 is on", result.stdout)

    def test_text_that_starts_with_a_used_key_fails(self) -> None:
        # TYPO3 reads "1 caches all" as the type of the setting.
        result = self.check(
            "# cat=a; type=string; label=Mode: How to cache; type=1 caches all\nm = 0\n"
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("not shown: type=1 caches all", result.stdout)

    def test_known_key_without_a_value_fails(self) -> None:
        result = self.check("# cat=a; label=Show the title; type\nx = 0\n")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("not shown: type", result.stdout)

    def test_every_cut_label_is_named(self) -> None:
        line = "  // cat=a; type=string; label=A: b; c\n  x = 1\n"
        result = self.check(f"group {{\n{line}{line}}}\n")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("ext_conf_template.txt:2: not shown: c", result.stdout)
        self.assertIn("ext_conf_template.txt:4: not shown: c", result.stdout)

    def test_complete_labels_pass(self) -> None:
        result = self.check(
            "# A note for developers; TYPO3 shows it nowhere\n"
            "# cat=a; type=options[One=1,Two=2]; label=Mode: One or two.;\n"
            "mode = 1; 2\n"
            "# label=LLL:EXT:demo/locallang.xlf:x; cat=b; type=string\n"
            "x = 1\n"
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(result.stdout, "")

    def test_label_without_a_setting_below_it_passes(self) -> None:
        label = "# cat=a; type=string; label=Old: first; second\n"
        for rest in ("#y = 1\n", "#y = 1\n\nz = 1\n", "\nz = 1\n", ""):
            with self.subTest(rest=rest):
                result = self.check(label + rest)
                self.assertEqual(result.returncode, 0, result.stdout)
        result = self.check(f"group {{\n{label}}}\n")
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_extension_without_settings_passes(self) -> None:
        self.assertEqual(self.check(None).returncode, 0)


class DocumentedCommandsTest(TempDirTestCase):
    """Checkpoint TC-196: documented commands that TYPO3 does not offer."""

    def check(self, files: dict[str, str]) -> subprocess.CompletedProcess[str]:
        for name, text in files.items():
            write(self.tmp / name, text)
        script = self.tmp / "checkpoint.sh"
        write(script, checkpoint_command("TC-196"))
        return run(script, cwd=self.tmp)

    def test_released_installation_text_fails(self) -> None:
        # README of netresearch/contexts and manual of netresearch/nr-landingpage.
        result = self.check(
            {
                "README.md": "vendor/bin/typo3 extension:activate contexts\n",
                "Documentation/Installation/Index.rst": (
                    ".. code-block:: bash\n\n"
                    "   vendor/bin/typo3 database:updateschema\n"
                ),
            }
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("README.md:1:", result.stdout)
        self.assertIn("Documentation/Installation/Index.rst:3:", result.stdout)

    def test_each_command_fails_alone(self) -> None:
        for command in (
            "vendor/bin/typo3 extension:activate demo",
            "vendor/bin/typo3 extension:deactivate demo",
            "vendor/bin/typo3 extension:install demo",
            ".Build/bin/typo3 extension:activate demo",
            "ddev typo3 extension:activate demo",
            "ddev exec typo3 extension:activate demo",
            "ddev typo3 database:updateschema",
            "vendor/bin/typo3\textension:activate demo",
            "vendor/bin/typo3\tdatabase:updateschema",
        ):
            with self.subTest(command=command):
                result = self.check({"README.md": f"{command}\n"})
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(command, result.stdout)

    def test_command_that_typo3_offers_passes(self) -> None:
        for command in (
            "vendor/bin/typo3 extension:setup",
            "typo3/sysext/core/bin/typo3 extension:activate demo",
            "The command extension:activate does not exist with Composer.",
        ):
            with self.subTest(command=command):
                result = self.check({"README.md": f"{command}\n"})
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual(result.stdout, "")

    def test_schema_command_passes_with_typo3_console(self) -> None:
        readme = "vendor/bin/typo3 database:updateschema\n"
        required = '{"require": {"helhum/typo3-console": "^8.2"}}\n'
        for files in (
            {"README.md": readme, "composer.json": required},
            {"README.md": f"With typo3-console installed:\n{readme}"},
            {"README.md": f"With TYPO3 Console installed:\n{readme}"},
            {
                "Documentation/Install:Guide.rst": (
                    f"With TYPO3 Console installed:\n{readme}"
                )
            },
        ):
            with self.subTest(files=files):
                result = self.check({"composer.json": "{}\n", **files})
                self.assertEqual(result.returncode, 0, result.stdout)

    def test_typo3_console_for_development_does_not_reach_the_site(self) -> None:
        result = self.check(
            {
                "README.md": "vendor/bin/typo3 database:updateschema\n",
                "composer.json": '{"require-dev": {"helhum/typo3-console": "^8.2"}}\n',
            }
        )
        self.assertEqual(result.returncode, 1, result.stdout)

    def test_typo3_console_does_not_excuse_extension_activate(self) -> None:
        result = self.check(
            {
                "README.md": "vendor/bin/typo3 extension:activate demo\n",
                "composer.json": '{"require": {"helhum/typo3-console": "^8.2"}}\n',
            }
        )
        self.assertEqual(result.returncode, 1, result.stdout)

    def test_history_passes(self) -> None:
        text = "vendor/bin/typo3 database:updateschema\n"
        result = self.check(
            {
                "Documentation/Adr/Adr018.rst": text,
                "Documentation/adr/0001.rst": text,
                "Documentation/Developer/ADR-001.rst": text,
                "Documentation/ChangeLog/Index.rst": text,
                "Documentation/Changelog.rst": text,
                "Documentation/CHANGELOG.md": text,
                "Documentation/ReleaseNotes.rst": text,
                "Documentation/decisions/0001.rst": text,
                "Documentation/releasenotes/1.0.rst": text,
                "Documentation/ReleaseNotes/1.0.rst": text,
            }
        )
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_extension_without_documentation_passes(self) -> None:
        self.assertEqual(self.check({}).returncode, 0)


class VerifyHarnessTest(TempDirTestCase):
    script = ROOT / "scripts" / "verify-harness.sh"

    def test_complete_level_one_passes(self) -> None:
        write(self.tmp / "AGENTS.md", "# Demo\n\n## Commands\n\n- none\n")
        (self.tmp / "docs").mkdir()
        result = run(self.script, "--level=1", "--format=text", cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn(
            "Summary: Level 1 COMPLETE | 0 error(s), 0 warning(s)", result.stdout
        )

    def test_missing_agents_md_fails(self) -> None:
        result = run(self.script, "--level=1", "--format=text", cwd=self.tmp)
        self.assertEqual(result.returncode, 1)
        self.assertIn("AGENTS.md missing at repo root", result.stdout)

    def test_broken_reference_is_a_warning(self) -> None:
        write(self.tmp / "AGENTS.md", "# Demo\n\n## Commands\n\n[x](missing.md)\n")
        result = run(self.script, "--check=refs", "--format=text", cwd=self.tmp)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("missing.md not found", result.stdout)

    def test_invalid_arguments_are_rejected(self) -> None:
        self.assertEqual(run(self.script, "--level=4", cwd=self.tmp).returncode, 1)
        self.assertEqual(run(self.script, "--bogus", cwd=self.tmp).returncode, 1)


if __name__ == "__main__":
    unittest.main()
