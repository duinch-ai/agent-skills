#!/usr/bin/env python3
"""
quick-tunnel controller script.
Manages Cloudflare Named Tunnels (with custom subdomains) and Quick Tunnels
for any local port without touching ~/.cloudflared/config.yml.
Uses Python 3 standard library only.
"""

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

STATE_DIR = Path.home() / ".config" / "quick-tunnel"
STATE_FILE = STATE_DIR / "state.json"
LOG_DIR = STATE_DIR / "logs"
CONFIG_DIR = STATE_DIR / "configs"
CLOUDFLARED_DIR = Path.home() / ".cloudflared"
DEFAULT_TUNNEL_NAME = "quick-tunnel"


def ensure_dirs() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)


def load_state() -> Dict[str, Any]:
    ensure_dirs()
    if STATE_FILE.exists():
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    data.setdefault("domains", [])
                    data.setdefault("domain_certs", {})
                    data.setdefault("last_domain", None)
                    data.setdefault("routes", [])
                    data.setdefault("daemons", {})
                    data.setdefault("quick_tunnels", [])
                    return data
        except Exception:
            pass
    return {
        "domains": [],
        "domain_certs": {},
        "last_domain": None,
        "routes": [],
        "daemons": {},
        "quick_tunnels": [],
    }


def save_state(state: Dict[str, Any]) -> None:
    ensure_dirs()
    tmp = STATE_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)
    tmp.replace(STATE_FILE)


def is_pid_alive(pid: Optional[int]) -> bool:
    if not pid or not isinstance(pid, int):
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def slugify_subdomain(raw: str) -> str:
    s = raw.strip().lower()
    # Strip npm scope like @org/pkg -> pkg
    if s.startswith("@") and "/" in s:
        s = s.split("/", 1)[1]
    s = re.sub(r"[^a-z0-9-]+", "-", s)
    s = re.sub(r"-{2,}", "-", s).strip("-")
    if not s:
        return "app"
    return s[:63].strip("-") or "app"


def extract_root_domain(hostname: str) -> Optional[str]:
    host = hostname.strip().lower().rstrip(".")
    parts = [p for p in host.split(".") if p]
    if len(parts) < 2:
        return None
    # Common two-level TLDs
    two_level_tlds = {
        "com.vn", "net.vn", "org.vn", "edu.vn", "gov.vn", "io.vn", "ai.vn",
        "co.uk", "org.uk", "ac.uk", "com.au", "net.au", "co.jp", "co.kr",
        "com.sg", "com.br", "com.mx", "co.nz", "co.in",
    }
    last_two = ".".join(parts[-2:])
    if last_two in two_level_tlds and len(parts) >= 3:
        return ".".join(parts[-3:])
    return last_two


def discover_domains_from_cloudflared() -> List[str]:
    found: List[str] = []
    cfg_path = CLOUDFLARED_DIR / "config.yml"
    if cfg_path.exists():
        try:
            text = cfg_path.read_text(encoding="utf-8", errors="ignore")
            for m in re.finditer(r"hostname\s*:\s*[\"']?([a-zA-Z0-9.-]+)[\"']?", text):
                root = extract_root_domain(m.group(1))
                if root and root not in found:
                    found.append(root)
        except Exception:
            pass

    # Also check cert-<domain>.pem naming convention in ~/.cloudflared
    if CLOUDFLARED_DIR.exists():
        for p in CLOUDFLARED_DIR.glob("cert-*.pem"):
            dom = p.name[len("cert-") : -len(".pem")].strip().lower()
            if "." in dom and dom not in found:
                found.append(dom)

    return found


def discover_domains_from_cf_api() -> List[str]:
    token = os.environ.get("CLOUDFLARE_API_TOKEN")
    if not token:
        return []
    req = urllib.request.Request(
        "https://api.cloudflare.com/client/v4/zones?status=active&per_page=50",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            if payload.get("success"):
                return [
                    z["name"].lower()
                    for z in payload.get("result", [])
                    if z.get("name")
                ]
    except Exception:
        pass
    return []


def sync_domains(state: Dict[str, Any]) -> List[str]:
    domains = list(state.get("domains", []))
    for src in (discover_domains_from_cloudflared(), discover_domains_from_cf_api()):
        for d in src:
            d_clean = d.strip().lower()
            if d_clean and d_clean not in domains:
                domains.append(d_clean)
    state["domains"] = domains
    # Register cert-<domain>.pem if present
    for d in domains:
        custom_cert = CLOUDFLARED_DIR / f"cert-{d}.pem"
        if custom_cert.exists() and d not in state["domain_certs"]:
            state["domain_certs"][d] = str(custom_cert)
    return domains


def infer_subdomain(cwd: Optional[str], port: Optional[int]) -> Tuple[str, str]:
    """Return (subdomain_slug, reason)."""
    if cwd:
        base = Path(cwd).expanduser().resolve()
        # 1. package.json
        pkg = base / "package.json"
        if pkg.exists():
            try:
                data = json.loads(pkg.read_text(encoding="utf-8"))
                name = data.get("name")
                if isinstance(name, str) and name.strip():
                    return slugify_subdomain(name), f"package.json ({name})"
            except Exception:
                pass
        # 2. pyproject.toml
        pyproj = base / "pyproject.toml"
        if pyproj.exists():
            try:
                text = pyproj.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r'^\s*name\s*=\s*["\']([^"\']+)["\']', text, re.MULTILINE)
                if m:
                    return slugify_subdomain(m.group(1)), f"pyproject.toml ({m.group(1)})"
            except Exception:
                pass
        # 3. Cargo.toml
        cargo = base / "Cargo.toml"
        if cargo.exists():
            try:
                text = cargo.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r'^\s*name\s*=\s*["\']([^"\']+)["\']', text, re.MULTILINE)
                if m:
                    return slugify_subdomain(m.group(1)), f"Cargo.toml ({m.group(1)})"
            except Exception:
                pass
        # 4. go.mod
        gomod = base / "go.mod"
        if gomod.exists():
            try:
                first_line = gomod.read_text(encoding="utf-8", errors="ignore").splitlines()[0]
                m = re.match(r"module\s+(\S+)", first_line)
                if m:
                    mod_tail = m.group(1).rstrip("/").split("/")[-1]
                    return slugify_subdomain(mod_tail), f"go.mod ({mod_tail})"
            except Exception:
                pass
        # 5. Directory basename (skip generic home/scratch dirs)
        if base.name and base != Path.home() and base.name not in ("scratch", "Desktop", "Documents", "Downloads", "/"):
            return slugify_subdomain(base.name), f"directory ({base.name})"

    if port:
        return f"app-{port}", f"port ({port})"
    return "local-app", "fallback"


def list_listening_ports() -> List[Dict[str, Any]]:
    """Detect local TCP listening ports via lsof."""
    results: List[Dict[str, Any]] = []
    seen = set()
    try:
        proc = subprocess.run(
            ["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        for line in proc.stdout.splitlines()[1:]:
            parts = line.split()
            if len(parts) < 9:
                continue
            cmd = parts[0]
            pid = parts[1]
            addr = parts[8]
            m = re.search(r":(\d+)$", addr)
            if not m:
                continue
            port = int(m.group(1))
            if (port, pid) in seen:
                continue
            seen.add((port, pid))
            results.append({"port": port, "process": cmd, "pid": int(pid), "address": addr})
    except Exception:
        pass
    results.sort(key=lambda x: x["port"])
    return results


def cleanup_dead_processes(state: Dict[str, Any]) -> None:
    # Clean dead quick tunnels
    alive_quick = []
    for qt in state.get("quick_tunnels", []):
        if is_pid_alive(qt.get("pid")):
            alive_quick.append(qt)
    state["quick_tunnels"] = alive_quick

    # Clean dead named tunnel daemons
    dead_tunnels = []
    for tname, info in state.get("daemons", {}).items():
        if not is_pid_alive(info.get("pid")):
            dead_tunnels.append(tname)
    for tname in dead_tunnels:
        state["daemons"].pop(tname, None)
        state["routes"] = [r for r in state.get("routes", []) if r.get("tunnel") != tname]


def get_cert_for_domain(state: Dict[str, Any], domain: str) -> Optional[str]:
    cert = state.get("domain_certs", {}).get(domain)
    if cert and Path(cert).expanduser().exists():
        return str(Path(cert).expanduser())
    default_cert = CLOUDFLARED_DIR / "cert.pem"
    if default_cert.exists():
        return str(default_cert)
    return None


def find_credentials_file(tunnel_id: str, tunnel_name: Optional[str] = None) -> Optional[str]:
    candidates = [
        CLOUDFLARED_DIR / f"{tunnel_id}.json",
        STATE_DIR / f"{tunnel_id}.json",
    ]
    if tunnel_name:
        candidates.append(STATE_DIR / f"{tunnel_name}.json")
    for c in candidates:
        if c.exists():
            try:
                data = json.loads(c.read_text(encoding="utf-8"))
                if data.get("TunnelID") and data.get("TunnelID") != tunnel_id:
                    continue
            except Exception:
                pass
            return str(c)
    return None


def ensure_named_tunnel(tunnel_name: str, cert_path: Optional[str]) -> Tuple[str, str]:
    """Ensure a named Cloudflare tunnel exists and return (tunnel_id, credentials_file)."""
    env = os.environ.copy()
    if cert_path:
        env["TUNNEL_ORIGIN_CERT"] = cert_path

    # List existing tunnels
    proc = subprocess.run(
        ["cloudflared", "tunnel", "list", "--output", "json"],
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        try:
            tunnels = json.loads(proc.stdout)
            for t in tunnels:
                deleted_at = t.get("deleted_at")
                is_deleted = bool(deleted_at) and not str(deleted_at).startswith("0001-01-01")
                if t.get("name") == tunnel_name and not is_deleted:
                    tid = t["id"]
                    creds = find_credentials_file(tid, tunnel_name)
                    if creds:
                        return tid, creds
        except Exception:
            pass

    # Create new tunnel
    creds_target = STATE_DIR / f"{tunnel_name}.json"
    cmd = ["cloudflared", "tunnel"]
    if cert_path:
        cmd += ["--origincert", cert_path]
    cmd += ["create", "--credentials-file", str(creds_target), tunnel_name]
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=20)
    if proc.returncode != 0:
        raise RuntimeError(
            f"Không thể tạo Cloudflare tunnel '{tunnel_name}': {proc.stderr.strip() or proc.stdout.strip()}"
        )

    # Parse tunnel ID from output or credentials file
    tid = None
    if creds_target.exists():
        try:
            data = json.loads(creds_target.read_text(encoding="utf-8"))
            tid = data.get("TunnelID")
        except Exception:
            pass
    if not tid:
        m = re.search(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", proc.stdout + proc.stderr)
        if m:
            tid = m.group(1)
    if not tid:
        raise RuntimeError("Đã tạo tunnel nhưng không lấy được Tunnel ID.")
    return tid, str(creds_target)


def route_dns(tunnel_name: str, fqdn: str, cert_path: Optional[str]) -> None:
    env = os.environ.copy()
    if cert_path:
        env["TUNNEL_ORIGIN_CERT"] = cert_path
    cmd = ["cloudflared", "tunnel"]
    if cert_path:
        cmd += ["--origincert", cert_path]
    cmd += ["route", "dns", "--overwrite-dns", tunnel_name, fqdn]
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=20)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"Không thể gắn DNS '{fqdn}': {err}")


def write_tunnel_config(tunnel_id: str, creds_file: str, routes: List[Dict[str, Any]], tunnel_name: str) -> Path:
    cfg_file = CONFIG_DIR / f"{tunnel_name}.yml"
    lines = [
        f"tunnel: {tunnel_id}",
        f"credentials-file: {creds_file}",
        "",
        "ingress:",
    ]
    for r in routes:
        lines.append(f"  - hostname: {r['fqdn']}")
        lines.append(f"    service: {r['service']}")
        if r.get("no_tls_verify"):
            lines.append("    originRequest:")
            lines.append("      noTLSVerify: true")
    lines.append("  - service: http_status:404")
    cfg_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return cfg_file


def restart_named_daemon(tunnel_name: str, cfg_file: Path, state: Dict[str, Any]) -> int:
    # Stop existing daemon for this tunnel if running
    old = state.get("daemons", {}).get(tunnel_name)
    if old and is_pid_alive(old.get("pid")):
        try:
            os.kill(old["pid"], signal.SIGTERM)
            for _ in range(20):
                if not is_pid_alive(old["pid"]):
                    break
                time.sleep(0.1)
        except OSError:
            pass

    log_file = LOG_DIR / f"{tunnel_name}.log"
    lf = open(log_file, "w", encoding="utf-8")
    proc = subprocess.Popen(
        ["cloudflared", "tunnel", "--config", str(cfg_file), "run", tunnel_name],
        stdout=lf,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )
    lf.close()

    # Wait up to 8s for registration or early exit
    deadline = time.time() + 8.0
    while time.time() < deadline:
        if proc.poll() is not None:
            log_tail = log_file.read_text(encoding="utf-8", errors="ignore")[-800:]
            raise RuntimeError(f"cloudflared thoát sớm (code {proc.returncode}):\n{log_tail}")
        text = log_file.read_text(encoding="utf-8", errors="ignore")
        if "Registered tunnel connection" in text:
            break
        time.sleep(0.3)

    state["daemons"][tunnel_name] = {
        "pid": proc.pid,
        "config": str(cfg_file),
        "log": str(log_file),
        "started_at": int(time.time()),
    }
    return proc.pid


def start_quick_tunnel(service_url: str, port: int, state: Dict[str, Any]) -> Dict[str, Any]:
    log_file = LOG_DIR / f"quick-{port}-{int(time.time())}.log"
    lf = open(log_file, "w", encoding="utf-8")
    proc = subprocess.Popen(
        ["cloudflared", "tunnel", "--url", service_url],
        stdout=lf,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )
    lf.close()

    public_url = None
    deadline = time.time() + 15.0
    while time.time() < deadline:
        if proc.poll() is not None:
            log_tail = log_file.read_text(encoding="utf-8", errors="ignore")[-800:]
            raise RuntimeError(f"Quick tunnel thoát sớm:\n{log_tail}")
        text = log_file.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", text)
        if m:
            public_url = m.group(0)
            break
        time.sleep(0.3)

    if not public_url:
        try:
            os.kill(proc.pid, signal.SIGTERM)
        except OSError:
            pass
        raise RuntimeError("Hết thời gian chờ URL trycloudflare.com.")

    entry = {
        "url": public_url,
        "service": service_url,
        "port": port,
        "pid": proc.pid,
        "log": str(log_file),
        "started_at": int(time.time()),
    }
    state["quick_tunnels"].append(entry)
    save_state(state)
    return entry


def cmd_discover(args: argparse.Namespace) -> None:
    state = load_state()
    cleanup_dead_processes(state)
    domains = sync_domains(state)
    save_state(state)

    sub, reason = infer_subdomain(args.cwd, args.port)
    ports = list_listening_ports()

    out = {
        "domains": domains,
        "last_domain": state.get("last_domain"),
        "need_domain_choice": (len(domains) > 1 and not state.get("last_domain")),
        "suggested_subdomain": sub,
        "subdomain_reason": reason,
        "listening_ports": ports,
        "active_routes": state.get("routes", []),
        "active_quick_tunnels": state.get("quick_tunnels", []),
    }
    print(json.dumps(out, indent=2, ensure_ascii=False))


def list_external_cloudflared(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Detect cloudflared tunnel processes running outside quick-tunnel state."""
    managed_pids = set()
    for info in state.get("daemons", {}).values():
        if info.get("pid"):
            managed_pids.add(int(info["pid"]))
    for qt in state.get("quick_tunnels", []):
        if qt.get("pid"):
            managed_pids.add(int(qt["pid"]))

    externals: List[Dict[str, Any]] = []
    try:
        proc = subprocess.run(
            ["ps", "-eo", "pid,etime,command"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        for line in proc.stdout.splitlines()[1:]:
            line = line.strip()
            if not line or "cloudflared" not in line:
                continue
            parts = line.split(None, 2)
            if len(parts) < 3:
                continue
            try:
                pid = int(parts[0])
            except ValueError:
                continue
            etime, cmd = parts[1], parts[2]
            if pid in managed_pids:
                continue
            if "tunnel" not in cmd:
                continue
            externals.append({
                "pid": pid,
                "uptime": etime,
                "command": cmd,
                "source": "external",
            })
    except Exception:
        pass
    return externals


def format_uptime(started_at: Optional[int]) -> str:
    if not started_at:
        return "-"
    secs = max(0, int(time.time()) - int(started_at))
    if secs < 60:
        return f"{secs}s"
    if secs < 3600:
        return f"{secs // 60}m{secs % 60:02d}s"
    return f"{secs // 3600}h{(secs % 3600) // 60:02d}m"


def cmd_list(args: argparse.Namespace) -> None:
    state = load_state()
    cleanup_dead_processes(state)
    domains = sync_domains(state)
    save_state(state)

    managed: List[Dict[str, Any]] = []
    for r in state.get("routes", []):
        daemon = state.get("daemons", {}).get(r.get("tunnel", ""), {})
        managed.append({
            "type": "named",
            "url": f"https://{r['fqdn']}",
            "fqdn": r["fqdn"],
            "subdomain": r["subdomain"],
            "domain": r["domain"],
            "service": r["service"],
            "port": r["port"],
            "tunnel": r["tunnel"],
            "pid": daemon.get("pid"),
            "uptime": format_uptime(r.get("started_at")),
            "source": "quick-tunnel",
        })

    for qt in state.get("quick_tunnels", []):
        managed.append({
            "type": "quick",
            "url": qt["url"],
            "fqdn": None,
            "subdomain": None,
            "domain": "trycloudflare.com",
            "service": qt["service"],
            "port": qt["port"],
            "tunnel": "trycloudflare",
            "pid": qt.get("pid"),
            "uptime": format_uptime(qt.get("started_at")),
            "source": "quick-tunnel",
        })

    external = list_external_cloudflared(state)

    if args.table:
        if not managed and not external:
            print("Không có tunnel nào đang chạy.")
            return
        if managed:
            print("=== Tunnel do quick-tunnel quản lý ===")
            print(f"{'TYPE':<6} {'URL':<38} {'LOCAL':<24} {'PID':<8} {'UPTIME'}")
            for m in managed:
                print(f"{m['type']:<6} {m['url']:<38} {m['service']:<24} {str(m['pid'] or '-'):<8} {m['uptime']}")
        if external:
            if managed:
                print()
            print("=== Tunnel cloudflared chạy bên ngoài ===")
            print(f"{'PID':<8} {'UPTIME':<12} {'COMMAND'}")
            for e in external:
                print(f"{e['pid']:<8} {e['uptime']:<12} {e['command']}")
        return

    out = {
        "last_domain": state.get("last_domain"),
        "domains": domains,
        "managed_tunnels": managed,
        "external_tunnels": external,
        "total_managed": len(managed),
        "total_external": len(external),
    }
    print(json.dumps(out, indent=2, ensure_ascii=False))


def cmd_status(args: argparse.Namespace) -> None:
    args.table = False
    cmd_list(args)


def cmd_logs(args: argparse.Namespace) -> None:
    state = load_state()
    cleanup_dead_processes(state)
    log_path: Optional[Path] = None

    if args.port:
        for qt in state.get("quick_tunnels", []):
            if qt.get("port") == args.port and qt.get("log"):
                log_path = Path(qt["log"])
                break
        if not log_path:
            for r in state.get("routes", []):
                if r.get("port") == args.port:
                    daemon = state.get("daemons", {}).get(r.get("tunnel", ""), {})
                    if daemon.get("log"):
                        log_path = Path(daemon["log"])
                    break
    elif args.tunnel:
        daemon = state.get("daemons", {}).get(args.tunnel, {})
        if daemon.get("log"):
            log_path = Path(daemon["log"])
        else:
            candidate = LOG_DIR / f"{args.tunnel}.log"
            if candidate.exists():
                log_path = candidate
    else:
        # Pick the most recently modified log file
        logs = sorted(LOG_DIR.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
        if logs:
            log_path = logs[0]

    if not log_path or not log_path.exists():
        print(json.dumps({"status": "no_logs", "message": "Không tìm thấy file log tunnel."}, indent=2, ensure_ascii=False))
        sys.exit(1)

    lines = log_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    tail = lines[-args.lines :]
    print(f"=== {log_path} (last {len(tail)} lines) ===")
    print("\n".join(tail))


def cmd_restart(args: argparse.Namespace) -> None:
    state = load_state()
    cleanup_dead_processes(state)
    restarted: List[Dict[str, Any]] = []

    target_tunnels = (
        [args.tunnel]
        if args.tunnel
        else list(state.get("daemons", {}).keys()) or list({r.get("tunnel") for r in state.get("routes", []) if r.get("tunnel")})
    )

    if not target_tunnels:
        print(json.dumps({"status": "nothing_to_restart", "message": "Không có named tunnel nào đang chạy để restart."}, indent=2, ensure_ascii=False))
        return

    for tname in target_tunnels:
        daemon = state.get("daemons", {}).get(tname, {})
        cfg_path = Path(daemon["config"]) if daemon.get("config") else CONFIG_DIR / f"{tname}.yml"
        if not cfg_path.exists():
            continue
        pid = restart_named_daemon(tname, cfg_path, state)
        restarted.append({"tunnel": tname, "pid": pid})

    save_state(state)
    print(json.dumps({"status": "restarted", "restarted": restarted}, indent=2, ensure_ascii=False))


def cmd_domains(args: argparse.Namespace) -> None:
    state = load_state()
    domains = sync_domains(state)

    if args.action == "list":
        save_state(state)
        print(json.dumps({"domains": domains, "last_domain": state.get("last_domain")}, indent=2, ensure_ascii=False))
    elif args.action == "add":
        dom = args.domain.strip().lower()
        if dom not in domains:
            domains.append(dom)
            state["domains"] = domains
        if args.cert:
            state["domain_certs"][dom] = str(Path(args.cert).expanduser().resolve())
        if args.select or not state.get("last_domain"):
            state["last_domain"] = dom
        save_state(state)
        print(json.dumps({"status": "added", "domain": dom, "domains": domains, "last_domain": state["last_domain"]}, indent=2, ensure_ascii=False))
    elif args.action == "select":
        dom = args.domain.strip().lower()
        if dom not in domains:
            domains.append(dom)
            state["domains"] = domains
        state["last_domain"] = dom
        save_state(state)
        print(json.dumps({"status": "selected", "last_domain": dom, "domains": domains}, indent=2, ensure_ascii=False))
    elif args.action == "remove":
        dom = args.domain.strip().lower()
        state["domains"] = [d for d in domains if d != dom]
        state["domain_certs"].pop(dom, None)
        if state.get("last_domain") == dom:
            state["last_domain"] = state["domains"][0] if len(state["domains"]) == 1 else None
        save_state(state)
        print(json.dumps({"status": "removed", "domain": dom, "domains": state["domains"], "last_domain": state["last_domain"]}, indent=2, ensure_ascii=False))


def cmd_start(args: argparse.Namespace) -> None:
    state = load_state()
    cleanup_dead_processes(state)
    domains = sync_domains(state)

    service_url = f"{args.protocol}://{args.host}:{args.port}"

    if args.quick:
        entry = start_quick_tunnel(service_url, args.port, state)
        print(json.dumps({"status": "running", "mode": "quick", **entry}, indent=2, ensure_ascii=False))
        return

    # Resolve domain
    domain = args.domain.strip().lower() if args.domain else None
    if not domain:
        if state.get("last_domain"):
            domain = state["last_domain"]
        elif len(domains) == 1:
            domain = domains[0]
        elif len(domains) > 1:
            save_state(state)
            print(json.dumps({
                "status": "need_domain_choice",
                "domains": domains,
                "message": "Có nhiều domain khả dụng và chưa có lựa chọn trước đó. Hãy hỏi người dùng chọn domain.",
            }, indent=2, ensure_ascii=False))
            sys.exit(2)
        else:
            save_state(state)
            print(json.dumps({
                "status": "no_domain",
                "message": "Chưa tìm thấy domain nào. Hãy thêm domain hoặc dùng chế độ --quick (trycloudflare.com).",
            }, indent=2, ensure_ascii=False))
            sys.exit(3)

    if domain not in domains:
        domains.append(domain)
        state["domains"] = domains
    state["last_domain"] = domain

    # Resolve subdomain
    if args.subdomain:
        sub = slugify_subdomain(args.subdomain)
        sub_reason = "user_specified"
    else:
        sub, sub_reason = infer_subdomain(args.cwd, args.port)

    fqdn = f"{sub}.{domain}"
    cert_path = get_cert_for_domain(state, domain)
    if not cert_path:
        print(json.dumps({
            "status": "no_cert",
            "domain": domain,
            "message": f"Không tìm thấy cert.pem cho Cloudflare. Hãy chạy `cloudflared tunnel login` trước hoặc dùng --quick.",
        }, indent=2, ensure_ascii=False))
        sys.exit(4)

    tunnel_name = DEFAULT_TUNNEL_NAME
    # If domain has a dedicated cert, give it its own tunnel name to keep certs cleanly separated
    if domain in state.get("domain_certs", {}):
        tunnel_name = f"{DEFAULT_TUNNEL_NAME}-{slugify_subdomain(domain.replace('.', '-'))}"

    try:
        tunnel_id, creds_file = ensure_named_tunnel(tunnel_name, cert_path)
        route_dns(tunnel_name, fqdn, cert_path)
    except Exception as e:
        print(json.dumps({"status": "error", "error": str(e)}, indent=2, ensure_ascii=False))
        sys.exit(1)

    # Update routes (replace if same fqdn already exists)
    routes = [r for r in state.get("routes", []) if r.get("fqdn") != fqdn]
    routes.append({
        "fqdn": fqdn,
        "subdomain": sub,
        "domain": domain,
        "service": service_url,
        "port": args.port,
        "tunnel": tunnel_name,
        "no_tls_verify": (args.protocol == "https"),
        "started_at": int(time.time()),
    })
    state["routes"] = routes

    tunnel_routes = [r for r in routes if r.get("tunnel") == tunnel_name]
    cfg_file = write_tunnel_config(tunnel_id, creds_file, tunnel_routes, tunnel_name)

    try:
        pid = restart_named_daemon(tunnel_name, cfg_file, state)
    except Exception as e:
        print(json.dumps({"status": "error", "error": str(e)}, indent=2, ensure_ascii=False))
        sys.exit(1)

    save_state(state)
    print(json.dumps({
        "status": "running",
        "mode": "named",
        "url": f"https://{fqdn}",
        "fqdn": fqdn,
        "subdomain": sub,
        "subdomain_reason": sub_reason,
        "domain": domain,
        "service": service_url,
        "tunnel": tunnel_name,
        "pid": pid,
        "active_routes_count": len(tunnel_routes),
    }, indent=2, ensure_ascii=False))


def cmd_stop(args: argparse.Namespace) -> None:
    state = load_state()
    cleanup_dead_processes(state)
    stopped: List[str] = []

    if args.all:
        for tname, info in list(state.get("daemons", {}).items()):
            pid = info.get("pid")
            if is_pid_alive(pid):
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass
            stopped.append(f"tunnel:{tname}")
        for qt in state.get("quick_tunnels", []):
            pid = qt.get("pid")
            if is_pid_alive(pid):
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass
            stopped.append(qt.get("url", f"port:{qt.get('port')}"))
        state["daemons"] = {}
        state["routes"] = []
        state["quick_tunnels"] = []
        save_state(state)
        print(json.dumps({"status": "stopped", "stopped": stopped}, indent=2, ensure_ascii=False))
        return

    # Stop specific PID (works for both managed quick tunnels and external cloudflared PIDs)
    if args.pid:
        target_pid = args.pid
        # Check if it's a managed quick tunnel
        remaining_quick = []
        matched_quick = False
        for qt in state.get("quick_tunnels", []):
            if qt.get("pid") == target_pid:
                matched_quick = True
                stopped.append(qt.get("url", f"pid:{target_pid}"))
            else:
                remaining_quick.append(qt)
        state["quick_tunnels"] = remaining_quick

        # Check if it's a managed named tunnel daemon
        for tname, info in list(state.get("daemons", {}).items()):
            if info.get("pid") == target_pid:
                state["daemons"].pop(tname, None)
                state["routes"] = [r for r in state.get("routes", []) if r.get("tunnel") != tname]
                stopped.append(f"tunnel:{tname} (pid:{target_pid})")

        if is_pid_alive(target_pid):
            try:
                os.kill(target_pid, signal.SIGTERM)
                if not stopped:
                    stopped.append(f"pid:{target_pid}")
            except OSError as e:
                print(json.dumps({"status": "error", "error": f"Không thể dừng PID {target_pid}: {e}"}, indent=2, ensure_ascii=False))
                sys.exit(1)
        elif not matched_quick and not stopped:
            print(json.dumps({"status": "not_found", "message": f"PID {target_pid} không còn chạy."}, indent=2, ensure_ascii=False))
            sys.exit(1)

        save_state(state)
        print(json.dumps({"status": "stopped", "stopped": stopped, "remaining_routes": state["routes"]}, indent=2, ensure_ascii=False))
        return

    # Normalize --url if provided
    url_norm = args.url.strip().rstrip("/") if args.url else None

    # Filter quick tunnels by port or url
    if args.port or url_norm:
        remaining_quick = []
        for qt in state.get("quick_tunnels", []):
            match_port = args.port and qt.get("port") == args.port
            match_url = url_norm and qt.get("url", "").rstrip("/") == url_norm
            if match_port or match_url:
                if is_pid_alive(qt.get("pid")):
                    try:
                        os.kill(qt["pid"], signal.SIGTERM)
                    except OSError:
                        pass
                stopped.append(qt.get("url", f"quick:{qt.get('port')}"))
            else:
                remaining_quick.append(qt)
        state["quick_tunnels"] = remaining_quick

    # Filter named routes by fqdn/subdomain, url, or port
    affected_tunnels = set()
    remaining_routes = []
    for r in state.get("routes", []):
        route_url = f"https://{r['fqdn']}"
        match_sub = args.subdomain and (
            r.get("fqdn") == args.subdomain or r.get("subdomain") == args.subdomain
        )
        match_url = url_norm and (route_url == url_norm or r.get("fqdn") == url_norm)
        match_port = args.port and r.get("port") == args.port
        if match_sub or match_url or match_port:
            stopped.append(route_url)
            affected_tunnels.add(r.get("tunnel"))
        else:
            remaining_routes.append(r)

    state["routes"] = remaining_routes

    for tname in affected_tunnels:
        t_routes = [r for r in remaining_routes if r.get("tunnel") == tname]
        daemon = state.get("daemons", {}).get(tname)
        if not t_routes:
            if daemon and is_pid_alive(daemon.get("pid")):
                try:
                    os.kill(daemon["pid"], signal.SIGTERM)
                except OSError:
                    pass
            state.get("daemons", {}).pop(tname, None)
        else:
            # Rewrite config and reload
            cfg_path = Path(daemon["config"]) if daemon and daemon.get("config") else CONFIG_DIR / f"{tname}.yml"
            # Read existing tunnel id & creds from cfg
            tid, creds = None, None
            if cfg_path.exists():
                text = cfg_path.read_text(encoding="utf-8", errors="ignore")
                m1 = re.search(r"^tunnel:\s*(\S+)", text, re.MULTILINE)
                m2 = re.search(r"^credentials-file:\s*(.+)$", text, re.MULTILINE)
                if m1:
                    tid = m1.group(1).strip()
                if m2:
                    creds = m2.group(1).strip()
            if tid and creds:
                write_tunnel_config(tid, creds, t_routes, tname)
                restart_named_daemon(tname, cfg_path, state)

    save_state(state)
    print(json.dumps({"status": "stopped", "stopped": stopped, "remaining_routes": state["routes"]}, indent=2, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser(description="Quick Cloudflare Tunnel controller")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_disc = subparsers.add_parser("discover", help="Discover domains, ports, and suggested subdomain")
    p_disc.add_argument("--cwd", default=os.getcwd(), help="Working directory to infer subdomain")
    p_disc.add_argument("--port", type=int, default=None, help="Target localhost port")
    p_disc.set_defaults(func=cmd_discover)

    p_list = subparsers.add_parser("list", help="List all active tunnels (managed + external cloudflared)")
    p_list.add_argument("--table", action="store_true", help="Print human-readable table instead of JSON")
    p_list.set_defaults(func=cmd_list)

    p_stat = subparsers.add_parser("status", help="Alias for list (JSON output)")
    p_stat.set_defaults(func=cmd_status)

    p_logs = subparsers.add_parser("logs", help="Show recent logs for a managed tunnel")
    p_logs.add_argument("--tunnel", default=None, help="Named tunnel name")
    p_logs.add_argument("--port", type=int, default=None, help="Local port of the tunnel")
    p_logs.add_argument("--lines", type=int, default=40, help="Number of tail lines (default: 40)")
    p_logs.set_defaults(func=cmd_logs)

    p_restart = subparsers.add_parser("restart", help="Restart managed named tunnel daemon(s)")
    p_restart.add_argument("--tunnel", default=None, help="Specific tunnel name (default: all active)")
    p_restart.set_defaults(func=cmd_restart)

    p_dom = subparsers.add_parser("domains", help="Manage known domains and last selected domain")
    p_dom.add_argument("action", choices=["list", "add", "select", "remove"])
    p_dom.add_argument("domain", nargs="?", help="Domain name (e.g. duinch.app)")
    p_dom.add_argument("--cert", help="Optional path to domain-specific origincert pem")
    p_dom.add_argument("--select", action="store_true", help="Also set as last_domain when adding")
    p_dom.set_defaults(func=cmd_domains)

    p_start = subparsers.add_parser("start", help="Expose a local port via Cloudflare Tunnel")
    p_start.add_argument("--port", type=int, required=True, help="Local port to expose")
    p_start.add_argument("--host", default="localhost", help="Local host (default: localhost)")
    p_start.add_argument("--protocol", choices=["http", "https"], default="http", help="Local protocol")
    p_start.add_argument("--subdomain", default=None, help="Subdomain slug (auto-inferred if omitted)")
    p_start.add_argument("--domain", default=None, help="Root domain (uses last_domain if omitted)")
    p_start.add_argument("--cwd", default=os.getcwd(), help="Working directory for subdomain inference")
    p_start.add_argument("--quick", action="store_true", help="Use temporary trycloudflare.com URL")
    p_start.set_defaults(func=cmd_start)

    p_stop = subparsers.add_parser("stop", help="Stop an active tunnel or route")
    p_stop.add_argument("--subdomain", default=None, help="Subdomain or FQDN to stop")
    p_stop.add_argument("--url", default=None, help="Full public URL to stop (named or trycloudflare)")
    p_stop.add_argument("--port", type=int, default=None, help="Local port to stop")
    p_stop.add_argument("--pid", type=int, default=None, help="Specific process PID to stop")
    p_stop.add_argument("--all", action="store_true", help="Stop all managed tunnels")
    p_stop.set_defaults(func=cmd_stop)

    args = parser.parse_args()
    if args.command == "domains" and args.action != "list" and not args.domain:
        parser.error(f"domains {args.action} requires a domain argument")
    args.func(args)


if __name__ == "__main__":
    main()
