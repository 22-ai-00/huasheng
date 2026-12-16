"""Black-box tests for AI skill definitions, API coverage matrix, and install.sh."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from huasheng.constants import ALL_ROUTES, NotifyMsgType

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = REPO_ROOT / "skills" / "huasheng"
SKILL_MD = SKILL_DIR / "SKILL.md"
OPENAI_YAML = SKILL_DIR / "agents" / "openai.yaml"
INSTALL_SH = SKILL_DIR / "scripts" / "install.sh"
API_COVERAGE_MD = REPO_ROOT / "docs" / "API_COVERAGE.md"


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    match = re.match(r"^---\n(.*?)\n---\n", text, flags=re.DOTALL)
    assert match is not None, "SKILL.md must begin with YAML frontmatter delimited by ---"
    raw_fm = match.group(1)
    result: dict[str, str] = {}
    for line in raw_fm.splitlines():
        if not line.strip() or line.strip().startswith("#"):
            continue
        if line.startswith((" ", "\t")):
            continue
        if ":" in line:
            key, val = line.split(":", 1)
            result[key.strip()] = val.strip().strip('"').strip("'")
    return result, raw_fm


def test_skill_markdown_frontmatter_and_reference_links() -> None:
    text = SKILL_MD.read_text(encoding="utf-8")
    fm, raw_fm = _parse_frontmatter(text)
    assert fm.get("name") == "huasheng"
    assert fm.get("version")
    assert "huasheng" in fm.get("description", "").lower()
    assert "metadata:" in raw_fm
    assert 'bins: ["huasheng"]' in raw_fm
    assert "huasheng --format json doctor" in text
    assert "setup keygen" in text
    assert "setup gateway-config" in text

    # Check all local markdown links resolve to real files under skills/huasheng
    links = re.findall(r"\[[^\]]+\]\(([^)]+)\)", text)
    assert links, "SKILL.md should link to local reference files"
    for target in links:
        if target.startswith(("http://", "https://", "#")):
            continue
        resolved = (SKILL_DIR / target).resolve()
        assert resolved.exists(), f"Broken local skill link in SKILL.md: {target}"


def test_openai_yaml_metadata() -> None:
    assert OPENAI_YAML.exists()
    content = OPENAI_YAML.read_text(encoding="utf-8")
    for required_key in (
        "interface:",
        "display_name:",
        "short_description:",
        "default_prompt:",
        "dependencies:",
        "tools:",
        "huasheng",
    ):
        assert required_key in content


def test_api_coverage_doc_lists_all_54_routes_and_push_types() -> None:
    content = API_COVERAGE_MD.read_text(encoding="utf-8")
    assert len(ALL_ROUTES) == 54
    missing_routes = [route for route in sorted(ALL_ROUTES) if route not in content]
    assert not missing_routes, f"Routes missing from docs/API_COVERAGE.md: {missing_routes}"

    for push_name in (
        "TrsStockDeliverMsgType",
        "TradeStockDeliverMsgType",
        "FuturesTradeStockDeliverMsgType",
        "OrderBookNotifyMsgType",
        "BrokerQueueNotifyMsgType",
        "BasicQotNotifyMsgType",
        "TickerNotifyMsgType",
    ):
        assert push_name in content
    assert len(NotifyMsgType) == 7


def _run_installer(args: list[str], home_dir: Path) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home_dir),
    }
    return subprocess.run(
        ["bash", str(INSTALL_SH), *args],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def test_installer_help_and_dry_run_make_no_changes(tmp_path: Path) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()

    help_res = _run_installer(["--help"], fake_home)
    assert help_res.returncode == 0
    assert "--skill-only" in help_res.stdout
    assert "--custom-dir" in help_res.stdout
    assert "--with-gateway" in help_res.stdout

    dry_res = _run_installer(["--dry-run", "--with-gateway"], fake_home)
    assert dry_res.returncode == 0
    assert "[dry-run]" in dry_res.stdout
    assert "setup gateway-install" in dry_res.stdout
    assert list(fake_home.iterdir()) == []


def test_installer_custom_target_idempotent_and_validation(tmp_path: Path) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    custom_dir = tmp_path / "custom-skills"

    # Missing --custom-dir must fail with exit code 2
    bad_res = _run_installer(["--skill-only", "--target", "custom"], fake_home)
    assert bad_res.returncode == 2
    assert "--custom-dir" in bad_res.stderr

    # First install
    res1 = _run_installer(
        ["--skill-only", "--target", "custom", "--custom-dir", str(custom_dir)],
        fake_home,
    )
    assert res1.returncode == 0, res1.stderr
    link_path = custom_dir / "huasheng"
    assert link_path.is_symlink()
    assert link_path.resolve() == SKILL_DIR.resolve()

    # Second install must be idempotent
    res2 = _run_installer(
        ["--skill-only", "--target", "custom", "--custom-dir", str(custom_dir)],
        fake_home,
    )
    assert res2.returncode == 0, res2.stderr
    assert link_path.is_symlink()
    assert link_path.resolve() == SKILL_DIR.resolve()


def test_installer_all_targets_under_isolated_home(tmp_path: Path) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()

    res = _run_installer(["--skill-only", "--target", "all"], fake_home)
    assert res.returncode == 0, res.stderr

    expected_links = [
        fake_home / ".agents" / "skills" / "huasheng",
        fake_home / ".gemini" / "config" / "skills" / "huasheng",
        fake_home / ".claude" / "skills" / "huasheng",
    ]
    for link in expected_links:
        assert link.is_symlink(), f"Expected symlink missing: {link}"
        assert link.resolve() == SKILL_DIR.resolve()


def test_installer_standalone_npx_skills_dir_falls_back_to_github(tmp_path: Path) -> None:
    isolated_home = tmp_path / "isolated_home"
    standalone_skill_dir = isolated_home / ".agents" / "skills" / "huasheng"
    standalone_skill_dir.parent.mkdir(parents=True)
    shutil.copytree(SKILL_DIR, standalone_skill_dir)

    standalone_installer = standalone_skill_dir / "scripts" / "install.sh"
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(isolated_home),
    }

    res = subprocess.run(
        ["bash", str(standalone_installer), "--cli-only", "--dry-run"],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert "git+https://github.com/22-ai-00/huasheng.git" in res.stdout

    override_res = subprocess.run(
        [
            "bash",
            str(standalone_installer),
            "--cli-only",
            "--source",
            "/custom/local/pkg",
            "--dry-run",
        ],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert override_res.returncode == 0, override_res.stderr
    assert "/custom/local/pkg" in override_res.stdout
