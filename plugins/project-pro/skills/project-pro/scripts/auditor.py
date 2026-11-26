"""Architecture boundary, file-size, secret-leak, OWASP, commit-msg, and harness portability auditor."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

from catalog import IGNORE_DIRS, SOURCE_EXTENSIONS, STACK_CATALOG
from detector import detect_project
from tasktracking import profile_provider, provider_info

TEXT_SCAN_EXTENSIONS = SOURCE_EXTENSIONS | {".json", ".yaml", ".yml", ".toml", ".properties", ".xml", ".env", ".sh"}
GENERATED_FILE_PATTERNS = (
    ".g.dart", ".freezed.dart", ".gr.dart", ".config.dart", ".gen.ts",
    ".d.ts", "_pb2.py", "_pb2_grpc.py", ".pb.go", ".generated.",
)
GENERATED_DIR_NAMES = {"migrations", "versions", "generated", "__generated__"}
ALLOWED_ENV_TEMPLATES = {".env.example", ".env.sample", ".env.template", ".env.defaults", ".env.test.example"}
SENSITIVE_EXTENSIONS = {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".mobileprovision"}
SENSITIVE_EXACT_NAMES = {"id_rsa", "id_ed25519", "id_ecdsa", "credentials.json"}

SECRET_REGEXES: list[tuple[str, re.Pattern[str]]] = [
    ("Private Key Block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PGP |DSA )?PRIVATE KEY-----")),
    ("AWS Access Key ID", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Google / Firebase API Key", re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b")),
    ("GitHub Personal/App Token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{36,}|github_pat_[A-Za-z0-9_]{22,})\b")),
    ("Anthropic API Key", re.compile(r"\bsk-ant-[A-Za-z0-9\-_]{20,}\b")),
    ("OpenAI API Key", re.compile(r"\bsk-(?:proj|svcacct)-[A-Za-z0-9\-_]{20,}\b")),
    ("Stripe Live Secret Key", re.compile(r"\b(?:sk|rk)_live_[0-9a-zA-Z]{20,}\b")),
    ("Slack Token", re.compile(r"\bxox[baprs]-[0-9A-Za-z\-]{10,}\b")),
    ("Hardcoded JWT Bearer Token", re.compile(r"\bBearer\s+eyJ[A-Za-z0-9_\-]{15,}\.eyJ[A-Za-z0-9_\-]{15,}\.")),
    (
        "Database URI with Embedded Password",
        re.compile(r"\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis)://[^/\s:@\"']+:[^/\s@\"']{4,}@(?!(?:localhost|127\.0\.0\.1))"),
    ),
    (
        "Hardcoded Secret/API-Key/Password Literal",
        re.compile(
            r"(?i)\b(?:api[_-]?key|secret[_-]?key|client[_-]?secret|access[_-]?token|auth[_-]?token|password|passwd)\b"
            r"\s*[:=]\s*[\"'](?![\"']|\$\{|process\.env|os\.environ|YOUR_|REPLACE_|CHANGE_ME|example|dummy|test|mock|<)[A-Za-z0-9/+_\-=!@#$%^&*]{12,}[\"']"
        ),
    ),
    (
        "Hardcoded Private LAN IP in Code Assignment/Default",
        re.compile(
            r"(?:[:=]\s*[\"'](?:(?:https?|wss?)://)?|default\w*\s*=\s*[\"']|host\w*\s*=\s*[\"']|url\w*\s*=\s*[\"'])"
            r"(?:192\.168\.\d{1,3}\.(?!1\b|10\b|50\b|100\b|254\b|255\b)\d{1,3}|172\.(?:1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3})\b"
        ),
    ),
    (
        "Hardcoded Static Pairing/Room Code Assignment",
        re.compile(
            r"(?i)\b(?:room[_-]?code|pairing[_-]?code|verify[_-]?code|pin[_-]?code|otp[_-]?code)\b"
            r"[^=\n]{0,30}=\s*[\"']\d{3}-\d{3}[\"']"
        ),
    ),
    (
        "Hardcoded Developer LAN IP / Static Code / Device ID",
        re.compile(r"\b(?:192\.168\.1\.13|883-716|482-195|R5CX11ABNMH|SM-S926B|samsung-s24|adb\.duinch\.app)\b"),
    ),
]

OWASP_REGEXES: list[tuple[str, str, re.Pattern[str]]] = [
    (
        "ERROR",
        "Potential SQL Injection (string interpolation/concatenation in SQL)",
        re.compile(
            r"(?i)(?:f[\"']\s*(?:SELECT\b[^\"'\n]*\bFROM|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b.*\{|"
            r"[\"']\s*(?:SELECT\b[^\"'\n]*\bFROM|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b[^\"'\n]*[\"']\s*\+|"
            r"`\s*(?:SELECT\b[^`]*\bFROM|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b[^`]*\$\{)"
        ),
    ),
    ("WARN", "Disabled TLS Certificate Verification", re.compile(r"(?:InsecureSkipVerify\s*:\s*true|verify\s*=\s*False|usesCleartextTraffic\s*=\s*\"true\")")),
    ("WARN", "Dangerous Dynamic Code Execution / Shell Interpolation", re.compile(r"(?:\bsubprocess\.(?:run|Popen|call)\([^)]*shell\s*=\s*True|\bdangerouslySetInnerHTML\b)")),
]

RUST_DOMAIN_IMPORT_RE = re.compile(
    r"(?m)^\s*(?:pub(?:\([^)]*\))?\s+)?use\s+"
    r"(?:(?:crate::)?(?:data|presentation|infrastructure|ui)::|crate::\{[^}]*\b(?:data|presentation|infrastructure|ui)::)"
)

COMMIT_MSG_RE = re.compile(
    r"^(?:Merge\b|Revert\b|(?:feat|fix|refactor|perf|security|test|docs|build|ci|chore|style)(?:\([a-zA-Z0-9_./\-]+\))?!?: .{3,})"
)


def _is_generated_file(rel_file: Path) -> bool:
    lower = rel_file.name.lower()
    return any(lower.endswith(pat) or pat in lower for pat in GENERATED_FILE_PATTERNS) or any(
        p.lower() in GENERATED_DIR_NAMES for p in rel_file.parts
    )


def _is_sensitive_filename(rel_file: Path) -> bool:
    lower = rel_file.name.lower()
    if lower in ALLOWED_ENV_TEMPLATES:
        return False
    if lower == ".env" or (lower.startswith(".env.") and not lower.endswith((".example", ".sample", ".template"))):
        return True
    return (
        Path(lower).suffix in SENSITIVE_EXTENSIONS
        or lower in SENSITIVE_EXACT_NAMES
        or (lower.startswith("service-account") and lower.endswith(".json"))
    )


def _candidate_files(target: Path, staged_only: bool) -> list[Path]:
    if staged_only:
        try:
            res = subprocess.run(
                ["git", "-C", str(target), "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
                check=True, capture_output=True, text=True,
            )
            return [
                target / ln.strip()
                for ln in res.stdout.splitlines()
                if ln.strip() and not any(part in IGNORE_DIRS for part in Path(ln.strip()).parts)
            ]
        except Exception:
            return []
    if (target / ".git").exists():
        try:
            res = subprocess.run(
                ["git", "-C", str(target), "ls-files", "--cached", "--others", "--exclude-standard"],
                check=True, capture_output=True, text=True,
            )
            return [
                target / ln.strip()
                for ln in res.stdout.splitlines()
                if ln.strip() and (target / ln.strip()).is_file()
                and not any(part in IGNORE_DIRS for part in Path(ln.strip()).parts)
            ]
        except Exception:
            pass
    collected: list[Path] = []
    for root, dirs, files in os.walk(target):
        dirs[:] = [d for d in dirs if d not in IGNORE_DIRS]
        collected.extend(Path(root) / f for f in files)
    return collected


def _redact(text: str) -> str:
    s = text.strip()
    return (s[:20] + "...[REDACTED]..." + s[-8:]) if len(s) > 48 else (s[:8] + "...[REDACTED]")


HARNESS_FILES = (
    ".githooks/pre-commit", ".githooks/commit-msg", ".githooks/pre-push",
    ".claude/settings.json", ".agents/hooks.json",
)
HOME_PATH_RE = re.compile(r"(?:/Users|/home)/[A-Za-z0-9._-]+/|[A-Za-z]:\\{1,2}Users\\{1,2}[A-Za-z0-9._-]+")


def _machine_specific_harness_paths(target: Path) -> list[str]:
    """List committed harness files that embed a user's home directory, which breaks hooks on other machines/CI."""
    hits: list[str] = []
    for rel in HARNESS_FILES:
        fpath = target / rel
        if fpath.is_file() and HOME_PATH_RE.search(fpath.read_text(encoding="utf-8", errors="ignore")):
            hits.append(rel)
    return hits


_DRIFT_EXTS = (
    ".py", ".go", ".kt", ".kts", ".java", ".ts", ".tsx", ".js", ".jsx", ".rs",
    ".dart", ".swift", ".c", ".cpp", ".h", ".hpp", ".md", ".json", ".yml",
    ".yaml", ".toml", ".sh", ".gradle", ".properties", ".xml", ".sql",
)
_BACKTICK_RE = re.compile(r"`([^`\n]+)`")


def _looks_like_rel_path(token: str) -> bool:
    if not token or any(ch in token for ch in (" ", "*", "<", ">", "{", "}", "|", ";", "=")):
        return False
    if token.startswith(("http://", "https://", "/", "~", "$", "-", ".")):
        if not token.startswith(("./", ".agents/", ".githooks/", ".github/", ".agent-team/")):
            return False
    clean = token.rstrip(".,:;")
    if clean.startswith("./"):
        clean = clean[2:]
    return "/" in clean or clean.endswith(_DRIFT_EXTS)


def check_agents_drift(target: Path) -> list[str]:
    """Verify backticked relative paths, Make targets, and script commands in AGENTS.md / CLAUDE.md exist."""
    target = Path(target)
    issues: list[str] = []
    seen: set[str] = set()
    makefile = target / "Makefile"
    makefile_text = makefile.read_text(encoding="utf-8", errors="ignore") if makefile.is_file() else None

    for doc_name in ("AGENTS.md", "CLAUDE.md"):
        doc = target / doc_name
        if not doc.is_file():
            continue
        text = doc.read_text(encoding="utf-8", errors="ignore")
        for raw in _BACKTICK_RE.findall(text):
            tok = raw.strip()
            if not tok or "<" in tok or ">" in tok or "*" in tok:
                continue
            m_make = re.match(r"^make\s+([A-Za-z0-9_.\-]+)$", tok)
            if m_make:
                if makefile_text is not None:
                    tgt = m_make.group(1)
                    if not re.search(rf"^{re.escape(tgt)}\s*:", makefile_text, re.M):
                        msg = f"AGENTS drift in `{doc_name}`: Make target `{tgt}` not found in Makefile."
                        if msg not in seen:
                            seen.add(msg)
                            issues.append(msg)
                continue
            m_script = re.match(r"^(?:python3?|bash|sh)\s+(\S+)", tok)
            if m_script:
                script_tok = m_script.group(1).lstrip("./")
                if not script_tok.startswith(("-", "$", "~")) and ("/" in script_tok or script_tok.endswith((".py", ".sh"))):
                    if not (target / script_tok).exists():
                        msg = f"AGENTS drift in `{doc_name}`: referenced script `{script_tok}` does not exist."
                        if msg not in seen:
                            seen.add(msg)
                            issues.append(msg)
                continue
            if _looks_like_rel_path(tok):
                rel = tok.rstrip(".,:;")
                if rel.startswith("./"):
                    rel = rel[2:]
                if not (target / rel).exists():
                    msg = f"AGENTS drift in `{doc_name}`: referenced path `{rel}` does not exist."
                    if msg not in seen:
                        seen.add(msg)
                        issues.append(msg)
    return issues


def _run_gitleaks(target: Path, staged_only: bool, runner=None) -> tuple[bool, list[str], list[str], list[str]]:
    exe = shutil.which("gitleaks")
    if not exe:
        return False, [], [], []
    run = runner or subprocess.run
    cmd = (
        [exe, "protect", "--staged", "--source", str(target), "--report-format", "json", "--report-path", "-", "--no-banner", "-q"]
        if staged_only
        else [exe, "detect", "--no-git", "--source", str(target), "--report-format", "json", "--report-path", "-", "--no-banner", "-q"]
    )
    try:
        proc = run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        return True, [], [f"[gitleaks] failed to run: {exc}"], []
    errors: list[str] = []
    warnings: list[str] = []
    passes: list[str] = []
    out = (proc.stdout or "").strip()
    if out:
        try:
            findings = json.loads(out)
        except ValueError:
            findings = []
        if isinstance(findings, list):
            for f in findings:
                rule = f.get("RuleID") or f.get("Description") or "secret"
                fpath = f.get("File") or "?"
                line = f.get("StartLine") or 0
                errors.append(f"[gitleaks] {rule} in `{fpath}:{line}`")
    if proc.returncode == 0 and not errors:
        passes.append("gitleaks: zero secrets detected.")
    elif proc.returncode not in (0, 1) and not errors:
        warnings.append(f"[gitleaks] exited with code {proc.returncode}")
    return True, errors, warnings, passes


def _run_semgrep(target: Path, staged_only: bool, runner=None) -> tuple[bool, list[str], list[str], list[str]]:
    exe = shutil.which("opengrep") or shutil.which("semgrep")
    if not exe:
        return False, [], [], []
    run = runner or subprocess.run
    tool = Path(exe).name
    if staged_only:
        files = [str(p) for p in _candidate_files(target, True) if p.is_file()]
        if not files:
            return True, [], [], [f"{tool}: no staged files to scan."]
        cmd = [exe, "--json", "--quiet", "--config", "auto", *files]
    else:
        cmd = [exe, "--json", "--quiet", "--config", "auto", str(target)]
    try:
        proc = run(cmd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        return True, [], [f"[{tool}] failed to run: {exc}"], []
    errors: list[str] = []
    warnings: list[str] = []
    passes: list[str] = []
    out = (proc.stdout or "").strip()
    if out:
        try:
            data = json.loads(out)
        except ValueError:
            data = {}
        for r in data.get("results", []) or []:
            sev = (r.get("extra", {}).get("severity") or "WARNING").upper()
            cid = r.get("check_id") or "rule"
            msg = (r.get("extra", {}).get("message") or cid).strip().splitlines()[0]
            fpath = r.get("path") or "?"
            line = (r.get("start") or {}).get("line") or 0
            entry = f"[{tool}] {cid} in `{fpath}:{line}`: {msg}"
            (errors if sev == "ERROR" else warnings).append(entry)
    if proc.returncode == 0 and not errors and not warnings:
        passes.append(f"{tool}: zero findings.")
    return True, errors, warnings, passes


def audit_project(target: Path, warn_lines: int = 300, max_lines: int = 450, staged_only: bool = False) -> dict[str, Any]:
    target = target.resolve()
    det = detect_project(target)
    stack = det["detected_stack"]
    stack_info = STACK_CATALOG.get(stack or "")
    errors: list[str] = []
    warnings: list[str] = []
    passes: list[str] = []

    if not staged_only:
        agents_md = target / "AGENTS.md"
        if agents_md.is_file():
            lc = len(agents_md.read_text(encoding="utf-8", errors="ignore").splitlines())
            if lc <= 200:
                passes.append(f"`AGENTS.md` present and concise ({lc} lines <= 200 budget).")
            else:
                warnings.append(f"`AGENTS.md` is {lc} lines (> 200 recommended). Move details into `.agents/rules/`.")
        else:
            warnings.append("Missing `AGENTS.md` at project root (run `project_pro.py init`).")

        if (target / ".agents" / "project-profile.json").is_file():
            passes.append("`.agents/project-profile.json` present.")
        else:
            warnings.append("Missing `.agents/project-profile.json` profile metadata.")

        if (target / ".githooks" / "pre-commit").is_file() and (target / ".githooks" / "pre-push").is_file():
            passes.append("Git security & quality hooks (`pre-commit`, `commit-msg`, `pre-push`) present.")
        else:
            warnings.append("Missing `.githooks/` (`pre-commit` / `pre-push`) security & quality gates.")

        tt = det.get("task_tracking")
        if tt == "ticked-not-initialized":
            pi = provider_info(profile_provider(det.get("existing_profile")))
            warnings.append(
                f"`task-tracking` is ticked but `{pi['config_file']}` is missing: run "
                + "`" + pi["init_cmd"].format(skill_dir=f"<{pi['skill']} skill dir>") + "`."
            )
        elif tt == "configured":
            passes.append("Task tracking configured (provider config present).")

        machine_paths = _machine_specific_harness_paths(target)
        if machine_paths:
            warnings.append(
                "Machine-specific absolute paths in harness files (use `$HOME/...`; re-run `init --force` or edit): "
                + ", ".join(f"`{p}`" for p in machine_paths)
            )
        else:
            passes.append("Harness hooks use portable paths (no hardcoded home directory).")

        warnings.extend(check_agents_drift(target))

    forbidden_patterns: list[str] = list(stack_info["domain_forbidden_imports"]) if stack_info else []
    scanned_code = 0
    scanned_sec = 0

    for fpath in _candidate_files(target, staged_only):
        if not fpath.is_file():
            continue
        try:
            rel_file = fpath.relative_to(target)
        except ValueError:
            continue

        if _is_sensitive_filename(rel_file):
            errors.append(f"Security Leak Blocked: Sensitive file `{rel_file}` must NOT be committed.")
            continue

        suffix = fpath.suffix.lower()
        is_code = suffix in SOURCE_EXTENSIONS
        if not (suffix in TEXT_SCAN_EXTENSIONS or rel_file.name.startswith(".env")):
            continue

        lines = fpath.read_text(encoding="utf-8", errors="ignore").splitlines()
        scanned_sec += 1
        is_test_or_scanner = any(
            t in str(rel_file).lower() for t in ("test", "spec", "mock", "fake", "fixture", "auditor.py", "check_project.py")
        )

        for idx, line in enumerate(lines, start=1):
            if line.startswith(("<<<<<<< ", ">>>>>>> ")):
                errors.append(f"Unresolved Git Merge Conflict Marker in `{rel_file}:{idx}`.")
                break
            if "project-pro-ignore" in line or "gitleaks:allow" in line or is_test_or_scanner:
                continue
            for sec_label, sec_re in SECRET_REGEXES:
                if sec_re.search(line):
                    errors.append(f"Hardcoded Secret Detected ({sec_label}) in `{rel_file}:{idx}` -> `{_redact(line)}`")
            if is_code:
                for sev, owasp_label, owasp_re in OWASP_REGEXES:
                    if owasp_re.search(line):
                        (errors if sev == "ERROR" else warnings).append(
                            f"Security Heuristic ({owasp_label}) in `{rel_file}:{idx}`"
                        )

        if is_code:
            scanned_code += 1
            if not _is_generated_file(rel_file):
                loc = len(lines)
                if loc > max_lines:
                    errors.append(
                        f"God-File Hard Limit Exceeded: `{rel_file}` has {loc} lines (> {max_lines} max). Split into smaller single-responsibility files!"
                    )
                elif loc > warn_lines:
                    warnings.append(f"Large File Warning: `{rel_file}` has {loc} lines (> {warn_lines} recommended).")

            parts_lower = [p.lower() for p in rel_file.parent.parts]
            if "domain" in parts_lower or any("coredomain" in p for p in parts_lower):
                for idx, line in enumerate(lines[:100], start=1):
                    s = line.strip()
                    for bad in forbidden_patterns:
                        if bad in s:
                            errors.append(f"Domain Boundary Leak in `{rel_file}:{idx}` -> forbidden dependency `{bad}`")
                    if re.search(r"\b(import|from)\b.*(\.presentation\.|\.data\.|/presentation/|/data/)", s):
                        if ".core.domain" not in s:
                            errors.append(f"Clean Arch Violation in `{rel_file}:{idx}` -> Domain imports outer layer (`{s}`)")
                if suffix == ".rs":
                    source = "\n".join(lines[:100])
                    for match in RUST_DOMAIN_IMPORT_RE.finditer(source):
                        line_number = source.count("\n", 0, match.start()) + 1
                        statement = lines[line_number - 1].strip()
                        errors.append(
                            f"Clean Arch Violation in `{rel_file}:{line_number}` -> Domain imports an outer Rust module (`{statement}`)"
                        )

    tools_used: list[str] = []
    gl_ok, gl_err, gl_warn, gl_pass = _run_gitleaks(target, staged_only)
    if gl_ok:
        tools_used.append("gitleaks")
        errors.extend(gl_err)
        warnings.extend(gl_warn)
        passes.extend(gl_pass)
    sg_ok, sg_err, sg_warn, sg_pass = _run_semgrep(target, staged_only)
    if sg_ok:
        tools_used.append("semgrep/opengrep")
        errors.extend(sg_err)
        warnings.extend(sg_warn)
        passes.extend(sg_pass)
    if not tools_used:
        tools_used.append("regex-fallback")

    if scanned_sec > 0 and not any("Secret" in e or "Sensitive file" in e or "[gitleaks]" in e for e in errors):
        passes.append(f"Zero hardcoded secrets or sensitive files across {scanned_sec} scanned files.")
    if scanned_code > 0 and not any("Domain" in e or "Clean Arch" in e for e in errors):
        passes.append(f"Zero Domain layer boundary leaks across {scanned_code} code files.")
    if scanned_code > 0 and not any("God-File" in e for e in errors):
        passes.append(f"All code files within hard size cap (<= {max_lines} LOC).")

    return {
        "target": str(target), "mode": "staged" if staged_only else "full", "stack": stack,
        "tools_used": tools_used,
        "scanned_files": scanned_code, "scanned_security_files": scanned_sec,
        "passes": passes, "warnings": warnings, "errors": errors,
        "status": "FAIL" if errors else ("WARN" if warnings else "PASS"),
    }


def format_audit_markdown(report: dict[str, Any]) -> str:
    scope = "Staged Git Index" if report["mode"] == "staged" else "Full Repository"
    lines = [
        f"## Project Pro Architecture & Security Audit ({scope}) — `{report['status']}`",
        f"- **Target**: `{report['target']}`",
        f"- **Stack**: `{report['stack'] or 'unknown'}` | **Code Files**: `{report['scanned_files']}` | **Security-Scanned**: `{report['scanned_security_files']}`\n",
    ]
    if report["errors"]:
        lines.extend(["### Blocking Errors (`[FAIL]`)", *[f"- [FAIL] {e}" for e in report["errors"]], ""])
    if report["warnings"]:
        lines.extend(["### Warnings (`[WARN]`)", *[f"- [WARN] {w}" for w in report["warnings"]], ""])
    if report["passes"]:
        lines.extend(["### Passed Gates (`[OK]`)", *[f"- [OK] {p}" for p in report["passes"]]])
    return "\n".join(lines)


def check_commit_message(msg_file: Path) -> int:
    non_comment = [ln for ln in msg_file.read_text(encoding="utf-8", errors="ignore").splitlines() if not ln.startswith("#")]
    header = non_comment[0].strip() if non_comment else ""
    body = "\n".join(non_comment)
    if not COMMIT_MSG_RE.match(header):
        sys.stderr.write(
            "[commit-msg BLOCKED] Follow Conventional Commits: <type>(<scope>): <description>\n"
            f"  Got: {header!r}\n"
        )
        return 1
    for sec_label, sec_re in SECRET_REGEXES:
        if sec_re.search(body):
            sys.stderr.write(f"[commit-msg BLOCKED] Potential secret ({sec_label}) inside commit message!\n")
            return 1
    return 0

