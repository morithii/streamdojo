"""DevSecOps guard-rails on the CI/CD pipeline itself - so they can't be removed by accident."""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = yaml.safe_load((ROOT / ".github/workflows/deploy.yml").read_text())
TEXT = (ROOT / ".github/workflows/deploy.yml").read_text()


def test_nothing_deploys_unless_tests_and_security_scans_pass():
    jobs = WORKFLOW["jobs"]
    assert set(jobs["deploy"]["needs"]) == {"checks", "security"}
    steps = " ".join(str(step.get("run", "")) + str(step.get("uses", "")) for step in jobs["security"]["steps"])
    for scanner in ("gitleaks", "bandit", "checkov", "pip-audit"):
        assert scanner in steps


def test_every_action_is_pinned_to_a_full_commit_sha():
    for action in re.findall(r"uses:\s*(\S+)", TEXT):
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", action), f"{action} is not pinned to a commit SHA"


def test_the_security_job_has_no_aws_access_and_only_reads():
    security = WORKFLOW["jobs"]["security"]
    assert security["permissions"] == {"contents": "read"}
    assert "configure-aws-credentials" not in str(security)


def test_every_skipped_checkov_check_has_a_reason():
    lines = (ROOT / ".checkov.yaml").read_text().splitlines()
    for i, line in enumerate(lines):
        if re.match(r"\s+- CKV_", line):
            above = [l for l in lines[max(0, i - 3):i] if l.strip().startswith("#") or re.match(r"\s+- CKV_", l)]
            assert above, f"{line.strip()} has no reason written above it"
