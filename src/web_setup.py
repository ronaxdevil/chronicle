"""Phone-Only QR Setup Wizard: local HTTP server, pure-Python QR encoder, and OAuth Callback Relay."""

from __future__ import annotations

import configparser
import http.client
import json
import re
import socket
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import ChroniclePaths

# ---------------------------------------------------------------------------
# Pure-Python ISO/IEC 18004 QR Code Generator (Byte mode, ECC Level L, V1-V6)
# Zero external dependencies so QR codes always render on muOS handhelds.
# ---------------------------------------------------------------------------

_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]

# Version specs for ECC Level L: (version, size, data_codewords, ec_codewords, alignment_centers)
_QR_SPECS = [
    (1, 21, 19, 7, []),
    (2, 25, 34, 10, [6, 18]),
    (3, 29, 55, 15, [6, 22]),
    (4, 33, 80, 20, [6, 26]),
    (5, 37, 108, 26, [6, 30]),
    (6, 41, 136, 18, [6, 34]),  # V6-L has 2 blocks of (68 data, 18 ec)
]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator_poly(degree: int) -> List[int]:
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        factor = _GF_EXP[i]
        for j, coeff in enumerate(poly):
            nxt[j] ^= coeff
            nxt[j + 1] ^= _gf_mul(coeff, factor)
        poly = nxt
    return poly


def _rs_remainder(data: List[int], ec_len: int) -> List[int]:
    gen = _rs_generator_poly(ec_len)
    rem = list(data) + [0] * ec_len
    for i in range(len(data)):
        factor = rem[i]
        if factor != 0:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], factor)
    return rem[len(data):]


def _format_bits_l(mask_id: int) -> int:
    # ECC Level L = 01 (binary) -> 5-bit data = (0b01 << 3) | mask_id
    data = (0b01 << 3) | mask_id
    rem = data << 10
    poly = 0b10100110111
    for bit in range(14, 9, -1):
        if rem & (1 << bit):
            rem ^= poly << (bit - 10)
    return ((data << 10) | rem) ^ 0b101010000010010


def generate_qr_matrix(text: str) -> List[List[bool]]:
    """Encode a UTF-8 string into a scannable QR code boolean matrix (True = dark module)."""
    raw = text.encode("utf-8")
    spec = None
    for s in _QR_SPECS:
        # Byte mode overhead: 4 bits mode + 8 bits len + 4 bits terminator = 2 bytes
        if len(raw) + 2 <= s[2]:
            spec = s
            break
    if spec is None:
        raw = raw[:130]
        spec = _QR_SPECS[-1]

    version, size, total_data_cw, ec_cw_per_block, align_centers = spec

    # Build bit stream: Byte mode (0100) + 8-bit length + payload
    bits: List[int] = [0, 1, 0, 0]
    for b in range(7, -1, -1):
        bits.append((len(raw) >> b) & 1)
    for byte in raw:
        for b in range(7, -1, -1):
            bits.append((byte >> b) & 1)

    max_bits = total_data_cw * 8
    bits.extend([0] * min(4, max_bits - len(bits)))
    while len(bits) % 8 != 0:
        bits.append(0)

    data_cw: List[int] = []
    for i in range(0, len(bits), 8):
        val = 0
        for b in bits[i : i + 8]:
            val = (val << 1) | b
        data_cw.append(val)

    pad_bytes = [0xEC, 0x11]
    idx = 0
    while len(data_cw) < total_data_cw:
        data_cw.append(pad_bytes[idx % 2])
        idx += 1

    # Reed-Solomon blocks (V1-V5 = 1 block, V6-L = 2 blocks of 68)
    if version == 6:
        b1, b2 = data_cw[:68], data_cw[68:]
        e1, e2 = _rs_remainder(b1, ec_cw_per_block), _rs_remainder(b2, ec_cw_per_block)
        codewords = []
        for i in range(68):
            codewords.append(b1[i])
            codewords.append(b2[i])
        for i in range(ec_cw_per_block):
            codewords.append(e1[i])
            codewords.append(e2[i])
    else:
        ec = _rs_remainder(data_cw, ec_cw_per_block)
        codewords = data_cw + ec

    stream_bits: List[int] = []
    for cw in codewords:
        for b in range(7, -1, -1):
            stream_bits.append((cw >> b) & 1)

    # Initialize grid and function-module mask
    grid = [[False] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def _set_func(r: int, c: int, val: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            grid[r][c] = val
            is_func[r][c] = True

    def _place_finder(tr: int, tc: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = tr + dr, tc + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_center = 2 <= dr <= 4 and 2 <= dc <= 4
                    _set_func(r, c, in_outer and (on_border or in_center))

    _place_finder(0, 0)
    _place_finder(0, size - 7)
    _place_finder(size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        _set_func(6, i, i % 2 == 0)
        _set_func(i, 6, i % 2 == 0)

    # Alignment patterns
    for ar in align_centers:
        for ac in align_centers:
            if (ar == 6 and ac == 6) or (ar == 6 and ac == size - 7) or (ar == size - 7 and ac == 6):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = max(abs(dr), abs(dc)) != 1
                    _set_func(ar + dr, ac + dc, val)

    # Reserve format info areas & dark module
    for i in range(9):
        if i != 6:
            _set_func(8, i, False)
            _set_func(i, 8, False)
    for i in range(8):
        _set_func(8, size - 1 - i, False)
        _set_func(size - 1 - i, 8, False)
    _set_func(size - 8, 8, True)  # Dark module

    # Place data bits in upward/downward zigzag
    bit_idx = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for row in rows:
            for c in (col, col - 1):
                if not is_func[row][c]:
                    val = bool(stream_bits[bit_idx]) if bit_idx < len(stream_bits) else False
                    grid[row][c] = val
                    bit_idx += 1
        upward = not upward
        col -= 2

    # Apply mask 0: (row + col) % 2 == 0 (clean, deterministic, valid per ISO 18004)
    mask_id = 0
    for r in range(size):
        for c in range(size):
            if not is_func[r][c] and (r + c) % 2 == 0:
                grid[r][c] = not grid[r][c]

    # Write format information bits for Level L + mask 0
    fmt = _format_bits_l(mask_id)
    for i in range(6):
        grid[8][i] = bool((fmt >> (14 - i)) & 1)
    grid[8][7] = bool((fmt >> 8) & 1)
    grid[8][8] = bool((fmt >> 7) & 1)
    grid[7][8] = bool((fmt >> 6) & 1)
    for i in range(6):
        grid[5 - i][8] = bool((fmt >> (5 - i)) & 1)

    for i in range(8):
        grid[8][size - 1 - i] = bool((fmt >> i) & 1)
    for i in range(7):
        grid[size - 7 + i][8] = bool((fmt >> (14 - i)) & 1)

    return grid


# ---------------------------------------------------------------------------
# Local IP Detection
# ---------------------------------------------------------------------------

def get_local_ip() -> str:
    for probe in (("8.8.8.8", 80), ("192.168.1.1", 80), ("10.255.255.255", 1)):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(0.4)
            s.connect(probe)
            ip = s.getsockname()[0]
            s.close()
            if ip and not ip.startswith("127."):
                return ip
        except OSError:
            continue
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    return "127.0.0.1"


# ---------------------------------------------------------------------------
# Phone-Only OAuth Callback Relay + rclone.conf Builder
# ---------------------------------------------------------------------------

OAUTH_PROVIDERS = {
    "drive": {"label": "Google Drive", "rclone_type": "drive"},
    "dropbox": {"label": "Dropbox", "rclone_type": "dropbox"},
    "onedrive": {"label": "OneDrive", "rclone_type": "onedrive"},
}


class OAuthRelaySession:
    """Manages an active `rclone authorize` child process and local callback relay."""

    def __init__(self, rclone_bin: Optional[Path], dev_mode: bool = False) -> None:
        self.rclone_bin = rclone_bin
        self.dev_mode = dev_mode
        self.proc: Optional[subprocess.Popen] = None
        self.provider: str = ""
        self.local_auth_url: str = ""
        self.provider_login_url: str = ""
        self.output_lines: List[str] = []
        self._reader_thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=2)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        self.proc = None

    def _read_output(self) -> None:
        assert self.proc is not None and self.proc.stdout is not None
        for line in iter(self.proc.stdout.readline, ""):
            with self._lock:
                self.output_lines.append(line.rstrip("\n"))

    def start(self, provider: str) -> Tuple[bool, str, str]:
        """Start `rclone authorize <provider>` and extract the real provider OAuth Location URL."""
        self.stop()
        self.provider = provider
        self.output_lines = []
        self.local_auth_url = ""
        self.provider_login_url = ""

        if provider not in OAUTH_PROVIDERS:
            return False, "", f"Unsupported OAuth provider: {provider}"

        if self.dev_mode and not self.rclone_bin:
            # Desktop --dev simulation mode without rclone installed
            self.local_auth_url = f"http://127.0.0.1:53682/auth?state=dev_demo_{provider}"
            self.provider_login_url = (
                f"https://accounts.example.com/oauth/{provider}"
                f"?redirect_uri=http://127.0.0.1:53682/&state=dev_demo_{provider}"
            )
            return True, self.provider_login_url, "Dev simulation OAuth session ready."

        if not self.rclone_bin:
            return False, "", "rclone binary not found. Run bin/fetch_rclone.sh first."

        cmd = [str(self.rclone_bin), "authorize", provider, "--auth-no-open-browser"]
        try:
            self.proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
        except OSError as exc:
            return False, "", f"Could not start rclone authorize: {exc}"

        self._reader_thread = threading.Thread(target=self._read_output, daemon=True)
        self._reader_thread.start()

        # Wait up to 8s for rclone to print its local 127.0.0.1:53682/auth?... URL
        deadline = time.time() + 8.0
        url_re = re.compile(r"(http://127\.0\.0\.1:\d+/auth\?[^\s]+)")
        while time.time() < deadline:
            with self._lock:
                joined = "\n".join(self.output_lines)
            m = url_re.search(joined)
            if m:
                self.local_auth_url = m.group(1)
                break
            if self.proc.poll() is not None:
                break
            time.sleep(0.15)

        if not self.local_auth_url:
            self.stop()
            return False, "", "Timed out waiting for rclone local auth URL."

        # Send a local non-redirecting HTTP GET to extract the real provider OAuth Location header
        location = self._extract_redirect_location(self.local_auth_url)
        if not location:
            return False, "", "Could not extract provider OAuth URL from rclone local server."

        self.provider_login_url = location
        return True, location, "Provider sign-in link ready."

    @staticmethod
    def _extract_redirect_location(local_url: str) -> Optional[str]:
        parsed = urllib.parse.urlparse(local_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 53682
        path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        try:
            conn = http.client.HTTPConnection(host, port, timeout=5)
            conn.request("GET", path)
            resp = conn.getresponse()
            loc = resp.getheader("Location")
            conn.close()
            return loc
        except OSError:
            return None

    def complete_with_redirect_url(self, pasted_url: str) -> Tuple[bool, str, str]:
        """Forward the phone's pasted 127.0.0.1:53682/?code=... URL locally and capture the JSON token."""
        pasted = pasted_url.strip()
        parsed = urllib.parse.urlparse(pasted)
        if parsed.hostname not in ("127.0.0.1", "localhost") or parsed.port != 53682:
            return False, "", "Please paste the full http://127.0.0.1:53682/?... URL from your browser address bar."
        qs = urllib.parse.parse_qs(parsed.query)
        if "code" not in qs and not self.dev_mode:
            return False, "", "Redirect URL is missing the ?code=... authorization parameter."

        if self.dev_mode and not self.rclone_bin:
            demo_token = json.dumps({
                "access_token": "dev_simulated_access_token",
                "token_type": "Bearer",
                "refresh_token": "dev_simulated_refresh_token",
                "expiry": "2030-01-01T00:00:00Z",
            })
            return True, demo_token, "Simulated OAuth token captured."

        if not self.proc or self.proc.poll() is not None:
            return False, "", "Authorization session expired. Tap Step 1 to start again."

        # Forward callback locally on the handheld
        try:
            with urllib.request.urlopen(pasted, timeout=10) as resp:
                resp.read()
        except Exception as exc:
            return False, "", f"Failed to relay callback to local rclone server: {exc}"

        # Wait up to 12s for rclone authorize to finish and print JSON token
        deadline = time.time() + 12.0
        while time.time() < deadline:
            if self.proc.poll() is not None:
                break
            time.sleep(0.15)

        if self._reader_thread:
            self._reader_thread.join(timeout=2)

        with self._lock:
            full_output = "\n".join(self.output_lines)

        token = extract_rclone_token_json(full_output)
        if not token:
            return False, "", "Could not parse OAuth token from rclone output."
        return True, token, "OAuth token captured!"


def extract_rclone_token_json(output: str) -> Optional[str]:
    """Extract the JSON token object emitted by `rclone authorize`."""
    # Look for a JSON object containing access_token
    for match in re.finditer(r"\{[^{}]*\"access_token\"[^{}]*\}", output):
        candidate = match.group(0).strip()
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict) and "access_token" in obj:
                return json.dumps(obj, separators=(",", ":"))
        except json.JSONDecodeError:
            continue
    return None


def write_rclone_oauth_config(
    rclone_conf: Path,
    provider: str,
    token_json: str,
    remote_name: str = "chronicle_cloud",
) -> Path:
    """Write or update a valid OAuth remote section in config/rclone.conf."""
    rclone_conf.parent.mkdir(parents=True, exist_ok=True)
    cp = configparser.ConfigParser()
    if rclone_conf.is_file():
        cp.read(rclone_conf, encoding="utf-8")

    rclone_type = OAUTH_PROVIDERS.get(provider, {}).get("rclone_type", provider)
    cp[remote_name] = {
        "type": rclone_type,
        "token": token_json,
    }
    if rclone_type == "drive":
        cp[remote_name]["scope"] = "drive"

    with rclone_conf.open("w", encoding="utf-8") as f:
        cp.write(f)
    return rclone_conf


def create_non_oauth_remote(
    paths: ChroniclePaths,
    provider_type: str,
    fields: Dict[str, str],
    remote_name: str = "chronicle_cloud",
) -> Tuple[bool, str]:
    """Configure MEGA, WebDAV/Nextcloud, or S3 via `rclone config create` (or dev fallback)."""
    allowed = {"mega", "webdav", "s3"}
    if provider_type not in allowed:
        return False, f"Unsupported provider: {provider_type}"

    paths.rclone_conf.parent.mkdir(parents=True, exist_ok=True)

    if paths.rclone_bin:
        cmd = [
            str(paths.rclone_bin),
            "--config",
            str(paths.rclone_conf),
            "config",
            "create",
            remote_name,
            provider_type,
        ]
        for k, v in fields.items():
            if v.strip():
                cmd.append(f"{k}={v.strip()}")
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
            if proc.returncode == 0:
                return True, f"Configured [{remote_name}] ({provider_type}) successfully."
            return False, proc.stderr.strip() or "rclone config create failed"
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, str(exc)

    # Fallback when rclone binary is not present (e.g. desktop --dev mode)
    cp = configparser.ConfigParser()
    if paths.rclone_conf.is_file():
        cp.read(paths.rclone_conf, encoding="utf-8")
    section: Dict[str, str] = {"type": provider_type}
    for k, v in fields.items():
        if v.strip():
            section[k] = v.strip()
    cp[remote_name] = section
    with paths.rclone_conf.open("w", encoding="utf-8") as f:
        cp.write(f)
    return True, f"[DEV] Saved [{remote_name}] ({provider_type}) to rclone.conf."


def import_rclone_conf_text(rclone_conf: Path, raw_text: str) -> Tuple[bool, List[str], str]:
    """Validate and save an uploaded rclone.conf file."""
    cp = configparser.ConfigParser()
    try:
        cp.read_string(raw_text)
    except configparser.Error as exc:
        return False, [], f"Invalid rclone.conf format: {exc}"

    sections = cp.sections()
    if not sections:
        return False, [], "No remote sections (e.g. [gdrive]) found in uploaded file."

    rclone_conf.parent.mkdir(parents=True, exist_ok=True)
    rclone_conf.write_text(raw_text.strip() + "\n", encoding="utf-8")
    return True, [f"{s}:" for s in sections], f"Imported {len(sections)} remote(s): {', '.join(sections)}"


# ---------------------------------------------------------------------------
# Mobile-Friendly, Zero-CDN HTML Wizard
# ---------------------------------------------------------------------------

WIZARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Chronicle — Phone Cloud Setup</title>
<style>
  :root {
    --bg: #0f1722; --card: #182334; --border: #2a3b52;
    --text: #eef3f9; --muted: #93a7be; --accent: #38bdf8;
    --orange: #ff5a1f; --ok: #22c55e; --err: #ef4444;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 16px; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: var(--bg); color: var(--text); line-height: 1.45;
  }
  .wrap { max-width: 520px; margin: 0 auto; }
  header { display: flex; align-items: center; justify-content: space-between; margin-bottom: 16px; }
  h1 { font-size: 1.25rem; margin: 0; letter-spacing: 0.04em; }
  .badge { font-size: 0.72rem; padding: 3px 8px; border-radius: 999px; background: #1e3a5f; color: var(--accent); font-weight: 600; }
  .tabs { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-bottom: 14px; }
  .tab {
    padding: 11px; border: 1px solid var(--border); background: var(--card); color: var(--muted);
    border-radius: 10px; font-weight: 600; cursor: pointer; font-size: 0.92rem;
  }
  .tab.active { background: var(--accent); color: #08121e; border-color: var(--accent); }
  .card {
    background: var(--card); border: 1px solid var(--border); border-radius: 14px;
    padding: 16px; margin-bottom: 14px;
  }
  h2 { font-size: 1rem; margin: 0 0 10px 0; }
  .step-num {
    display: inline-block; width: 22px; height: 22px; border-radius: 50%; background: var(--orange);
    color: #fff; text-align: center; line-height: 22px; font-size: 0.78rem; font-weight: 700; margin-right: 6px;
  }
  .providers { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin-bottom: 12px; }
  .prov-btn {
    padding: 12px 6px; border: 1px solid var(--border); background: #111b29; color: var(--text);
    border-radius: 10px; font-weight: 600; cursor: pointer; font-size: 0.86rem;
  }
  .prov-btn.selected { border-color: var(--accent); background: #17304d; color: var(--accent); }
  .btn {
    display: block; width: 100%; padding: 13px; border: none; border-radius: 10px;
    font-weight: 700; font-size: 0.96rem; cursor: pointer; text-align: center; text-decoration: none;
  }
  .btn-primary { background: var(--accent); color: #08121e; }
  .btn-orange { background: var(--orange); color: #fff; }
  .btn-muted { background: #243449; color: var(--text); }
  label { display: block; font-size: 0.84rem; color: var(--muted); margin: 10px 0 4px; }
  input, select, textarea {
    width: 100%; padding: 11px; border-radius: 8px; border: 1px solid var(--border);
    background: #0d1520; color: var(--text); font-size: 0.94rem;
  }
  textarea { min-height: 110px; font-family: monospace; font-size: 0.82rem; }
  .hint { font-size: 0.82rem; color: var(--muted); margin: 8px 0; }
  .callout {
    background: #102033; border-left: 3px solid var(--accent); padding: 10px 12px;
    border-radius: 6px; font-size: 0.84rem; margin: 10px 0;
  }
  .status { padding: 12px; border-radius: 10px; font-size: 0.9rem; margin-top: 10px; display: none; }
  .status.ok { display: block; background: rgba(34,197,94,0.16); border: 1px solid var(--ok); color: #86efac; }
  .status.err { display: block; background: rgba(239,68,68,0.16); border: 1px solid var(--err); color: #fca5a5; }
  .hidden { display: none; }
  details { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 12px 16px; }
  summary { cursor: pointer; font-weight: 600; color: var(--muted); font-size: 0.9rem; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>CHRONICLE CLOUD</h1>
    <span class="badge">PHONE SETUP</span>
  </header>

  <div class="tabs">
    <button class="tab active" id="tab-oauth" onclick="switchTab('oauth')">Google / Dropbox / OneDrive</button>
    <button class="tab" id="tab-direct" onclick="switchTab('direct')">MEGA / WebDAV / S3</button>
  </div>

  <!-- OAuth Callback Relay Flow -->
  <div id="panel-oauth">
    <div class="card">
      <h2><span class="step-num">1</span>Pick Your Cloud Provider</h2>
      <div class="providers">
        <button class="prov-btn selected" id="prov-drive" onclick="selectProvider('drive')">Google Drive</button>
        <button class="prov-btn" id="prov-dropbox" onclick="selectProvider('dropbox')">Dropbox</button>
        <button class="prov-btn" id="prov-onedrive" onclick="selectProvider('onedrive')">OneDrive</button>
      </div>
      <button class="btn btn-primary" onclick="startOAuth()">Generate Sign-In Link</button>
    </div>

    <div class="card hidden" id="oauth-step2">
      <h2><span class="step-num">2</span>Sign In on Your Phone</h2>
      <p class="hint">Tap below to sign in and approve access. After tapping <strong>Allow</strong>, your browser will show a normal <em>"This site can't be reached"</em> page—that is expected!</p>
      <a class="btn btn-orange" id="oauth-login-link" href="#" target="_blank" rel="noopener">Sign in to Provider</a>
      <div class="callout">
        <strong>Important:</strong> Copy the full URL from your browser's address bar starting with <code>http://127.0.0.1:53682/?...</code> and paste it in Step 3 below.
      </div>
    </div>

    <div class="card hidden" id="oauth-step3">
      <h2><span class="step-num">3</span>Paste Redirect Link</h2>
      <label for="redirect-url">Browser Address Bar URL</label>
      <input type="url" id="redirect-url" placeholder="http://127.0.0.1:53682/?state=...&code=...">
      <div style="height:10px"></div>
      <button class="btn btn-primary" onclick="finishOAuth()">Complete Cloud Setup</button>
    </div>
  </div>

  <!-- Non-OAuth 1-Step Form -->
  <div id="panel-direct" class="hidden">
    <div class="card">
      <h2>Direct Login (No Redirect Needed)</h2>
      <label for="direct-type">Provider</label>
      <select id="direct-type" onchange="renderDirectFields()">
        <option value="mega">MEGA</option>
        <option value="webdav">WebDAV / Nextcloud</option>
        <option value="s3">S3 Compatible Storage</option>
      </select>
      <div id="direct-fields"></div>
      <div style="height:12px"></div>
      <button class="btn btn-primary" onclick="submitDirect()">Connect &amp; Verify</button>
    </div>
  </div>

  <!-- Power-User Upload -->
  <details>
    <summary>Power User: Upload or Paste Existing rclone.conf</summary>
    <label for="conf-file">Choose rclone.conf file</label>
    <input type="file" id="conf-file" onchange="loadConfFile(this)">
    <label for="conf-text">Or paste rclone.conf contents</label>
    <textarea id="conf-text" placeholder="[gdrive]&#10;type = drive&#10;token = {...}"></textarea>
    <div style="height:10px"></div>
    <button class="btn btn-muted" onclick="uploadConf()">Import rclone.conf</button>
  </details>

  <div class="status" id="status-box"></div>
</div>

<script>
let currentProvider = 'drive';

function showStatus(ok, msg) {
  const box = document.getElementById('status-box');
  box.className = 'status ' + (ok ? 'ok' : 'err');
  box.textContent = msg;
}

function switchTab(tab) {
  document.getElementById('tab-oauth').classList.toggle('active', tab === 'oauth');
  document.getElementById('tab-direct').classList.toggle('active', tab === 'direct');
  document.getElementById('panel-oauth').classList.toggle('hidden', tab !== 'oauth');
  document.getElementById('panel-direct').classList.toggle('hidden', tab !== 'direct');
}

function selectProvider(p) {
  currentProvider = p;
  ['drive', 'dropbox', 'onedrive'].forEach(id => {
    document.getElementById('prov-' + id).classList.toggle('selected', id === p);
  });
}

async function startOAuth() {
  showStatus(true, 'Starting authorization on handheld...');
  try {
    const res = await fetch('/api/oauth/start', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({provider: currentProvider})
    });
    const data = await res.json();
    if (!data.ok) { showStatus(false, data.message); return; }
    const link = document.getElementById('oauth-login-link');
    link.href = data.auth_url;
    link.textContent = 'Sign in to ' + data.provider_label;
    document.getElementById('oauth-step2').classList.remove('hidden');
    document.getElementById('oauth-step3').classList.remove('hidden');
    showStatus(true, 'Link ready! Tap Step 2, approve access, then paste the 127.0.0.1 URL in Step 3.');
  } catch (e) { showStatus(false, 'Connection error: ' + e); }
}

async function finishOAuth() {
  const url = document.getElementById('redirect-url').value.trim();
  if (!url) { showStatus(false, 'Please paste the redirect URL first.'); return; }
  showStatus(true, 'Completing setup & verifying cloud connection...');
  try {
    const res = await fetch('/api/oauth/complete', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({provider: currentProvider, redirect_url: url})
    });
    const data = await res.json();
    showStatus(data.ok, data.message);
  } catch (e) { showStatus(false, 'Connection error: ' + e); }
}

function renderDirectFields() {
  const t = document.getElementById('direct-type').value;
  const el = document.getElementById('direct-fields');
  if (t === 'mega') {
    el.innerHTML = '<label>Email</label><input id="f-user" type="email" placeholder="you@example.com">' +
                   '<label>Password</label><input id="f-pass" type="password">';
  } else if (t === 'webdav') {
    el.innerHTML = '<label>WebDAV / Nextcloud URL</label><input id="f-url" type="url" placeholder="https://cloud.example.com/remote.php/dav/files/user/">' +
                   '<label>Username</label><input id="f-user" type="text">' +
                   '<label>Password / App Password</label><input id="f-pass" type="password">';
  } else {
    el.innerHTML = '<label>Endpoint URL</label><input id="f-endpoint" type="url" placeholder="https://s3.amazonaws.com">' +
                   '<label>Access Key ID</label><input id="f-access_key_id" type="text">' +
                   '<label>Secret Access Key</label><input id="f-secret_access_key" type="password">' +
                   '<label>Region</label><input id="f-region" type="text" value="us-east-1">';
  }
}

async function submitDirect() {
  const t = document.getElementById('direct-type').value;
  const fields = {};
  document.querySelectorAll('#direct-fields input').forEach(inp => {
    fields[inp.id.replace('f-', '')] = inp.value;
  });
  showStatus(true, 'Saving remote and verifying...');
  try {
    const res = await fetch('/api/direct', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({provider: t, fields})
    });
    const data = await res.json();
    showStatus(data.ok, data.message);
  } catch (e) { showStatus(false, 'Connection error: ' + e); }
}

function loadConfFile(input) {
  if (!input.files || !input.files[0]) return;
  const reader = new FileReader();
  reader.onload = () => { document.getElementById('conf-text').value = reader.result; };
  reader.readAsText(input.files[0]);
}

async function uploadConf() {
  const content = document.getElementById('conf-text').value;
  if (!content.trim()) { showStatus(false, 'Please choose or paste an rclone.conf first.'); return; }
  try {
    const res = await fetch('/api/import', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({content})
    });
    const data = await res.json();
    showStatus(data.ok, data.message);
  } catch (e) { showStatus(false, 'Connection error: ' + e); }
}

renderDirectFields();
</script>
</body>
</html>
"""


class WebSetupServer:
    """Runs the local Phone-Only QR Setup HTTP server in a background thread."""

    def __init__(self, paths: ChroniclePaths, cloud_sync: Any, port: int = 8080) -> None:
        self.paths = paths
        self.cloud_sync = cloud_sync
        self.port = port
        self.server: Optional[ThreadingHTTPServer] = None
        self.thread: Optional[threading.Thread] = None
        self.relay = OAuthRelaySession(paths.rclone_bin, dev_mode=paths.dev_mode)
        self.last_event: str = "Waiting for phone to scan QR code..."
        self.connected_remote: Optional[str] = None
        self.url: str = ""

    def start(self) -> str:
        if self.server is not None:
            return self.url

        host_ip = "127.0.0.1" if self.paths.dev_mode else get_local_ip()
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return  # Keep handheld stdout clean

            def _send_json(self, payload: Dict[str, Any], code: int = 200) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _read_json(self) -> Dict[str, Any]:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    return json.loads(raw.decode("utf-8"))
                except json.JSONDecodeError:
                    return {}

            def do_GET(self) -> None:
                if self.path in ("/", "/index.html"):
                    body = WIZARD_HTML.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path == "/api/status":
                    self._send_json({
                        "ok": True,
                        "event": parent.last_event,
                        "connected_remote": parent.connected_remote,
                        "remotes": parent.cloud_sync.detect_remotes(),
                    })
                else:
                    self.send_error(404)

            def do_POST(self) -> None:
                data = self._read_json()
                if self.path == "/api/oauth/start":
                    provider = str(data.get("provider", "drive"))
                    ok, auth_url, msg = parent.relay.start(provider)
                    parent.last_event = msg
                    self._send_json({
                        "ok": ok,
                        "auth_url": auth_url,
                        "provider_label": OAUTH_PROVIDERS.get(provider, {}).get("label", provider),
                        "message": msg,
                    })
                elif self.path == "/api/oauth/complete":
                    provider = str(data.get("provider", parent.relay.provider or "drive"))
                    redirect_url = str(data.get("redirect_url", ""))
                    ok, token_json, msg = parent.relay.complete_with_redirect_url(redirect_url)
                    if not ok:
                        parent.last_event = msg
                        self._send_json({"ok": False, "message": msg})
                        return
                    write_rclone_oauth_config(parent.paths.rclone_conf, provider, token_json)
                    v_ok, v_msg = parent.cloud_sync.verify_remote("chronicle_cloud:")
                    if v_ok:
                        parent.connected_remote = "chronicle_cloud:"
                        parent.last_event = f"Connected! Remote: chronicle_cloud: ({provider})"
                        self._send_json({"ok": True, "message": f"Connected! {v_msg}"})
                    else:
                        parent.last_event = f"Saved config, verify warning: {v_msg}"
                        self._send_json({"ok": True, "message": f"Saved rclone.conf ({v_msg})"})
                elif self.path == "/api/direct":
                    provider = str(data.get("provider", ""))
                    fields = data.get("fields") or {}
                    ok, msg = create_non_oauth_remote(parent.paths, provider, fields)
                    if ok:
                        v_ok, v_msg = parent.cloud_sync.verify_remote("chronicle_cloud:")
                        parent.connected_remote = "chronicle_cloud:"
                        parent.last_event = f"Connected: chronicle_cloud: ({provider})"
                        self._send_json({"ok": True, "message": f"{msg} {v_msg}"})
                    else:
                        parent.last_event = msg
                        self._send_json({"ok": False, "message": msg})
                elif self.path == "/api/import":
                    content = str(data.get("content", ""))
                    ok, remotes, msg = import_rclone_conf_text(parent.paths.rclone_conf, content)
                    if ok and remotes:
                        parent.connected_remote = remotes[0]
                    parent.last_event = msg
                    self._send_json({"ok": ok, "remotes": remotes, "message": msg})
                else:
                    self.send_error(404)

        self.server = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
        actual_port = self.server.server_address[1]
        self.url = f"http://{host_ip}:{actual_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self.url

    def stop(self) -> None:
        self.relay.stop()
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        self.thread = None
