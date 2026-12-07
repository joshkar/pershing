<p align="center">
  <img src="docs/st-cover.png" alt="Pershing" width="820"/>
</p>

<h1 align="center">Pershing</h1>

<p align="center">
  <b>Phishing &amp; social-engineering framework — clone any page, inject capture payloads, harvest credentials and sessions from one live panel.</b>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-3.1.0-2E7BFF?style=flat-square" alt="Version"/>
  <img src="https://img.shields.io/badge/PHP-7.4+-777bb4?style=flat-square&logo=php&logoColor=white" alt="PHP 7.4+"/>
  <img src="https://img.shields.io/badge/license-Non--Commercial-red?style=flat-square" alt="Non-Commercial"/>
</p>

<p align="center">
  <sub>For authorized security testing and research only. Use within legal boundaries. See <a href="#disclaimer">Disclaimer</a>.</sub>
</p>

---

## How It Works

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/flow-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="docs/flow-light.png">
    <img alt="Pershing Flow" src="docs/flow-dark.png" width="820"/>
  </picture>
</p>

Pershing renders a copy of the target page, swaps in capture modules that run client-side, and relays everything the visitor's browser gives up back to a real-time operator dashboard.

---

## Features

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/features-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="docs/features-light.png">
    <img alt="Pershing Features" src="docs/features-dark.png" width="820"/>
  </picture>
</p>

---

## Screenshots

<details open>
<summary><sub>Click to expand / collapse</sub></summary>
<br>

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/dashboard.png" alt="Dashboard"/>
      <br><sub><b>Dashboard</b> — live operator panel</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/targets.png" alt="Targets"/>
      <br><sub><b>Targets</b> — clone &amp; host a page</sub>
    </td>
  </tr>
  <tr>
    <td align="center">
      <img src="docs/screenshots/credentials.png" alt="Credentials"/>
      <br><sub><b>Credentials</b> — captured logins</sub>
    </td>
    <td align="center">
      <img src="docs/screenshots/devices.png" alt="Devices"/>
      <br><sub><b>Devices</b> — browser fingerprints</sub>
    </td>
  </tr>
  <tr>
    <td align="center">
      <img src="docs/screenshots/captures.png" alt="Captures"/>
      <br><sub><b>Captures</b> — camera frames</sub>
    </td>
    <td align="center">
      <img src="docs/screenshots/audio.png" alt="Audio"/>
      <br><sub><b>Audio</b> — mic recordings</sub>
    </td>
  </tr>
  <tr>
    <td align="center">
      <img src="docs/screenshots/geo.png" alt="Geo Data"/>
      <br><sub><b>Geo Data</b> — location pings</sub>
    </td>
    <td align="center">
      <img src="docs/screenshots/login.png" alt="Login"/>
      <br><sub><b>Login</b> — operator sign-in</sub>
    </td>
  </tr>
</table>

</details>

---

## Quick Start

```bash
git clone https://github.com/joshkar/Pershing.git
cd Pershing
bash deploy.sh --local    # installs PHP + extensions (macOS & Linux)
php run-local.php          # → http://localhost:2525  (admin / admin)
```

<details>
<summary><b>Local setup details</b></summary>

<br>

`--local` installs only what's needed to run on your own machine — no nginx, systemd, or TLS.

| Platform | Package Manager | Root |
|----------|-----------------|------|
| macOS | Homebrew | No |
| Debian / Ubuntu | apt | Yes |
| RHEL / Fedora | dnf | Yes |

**Requirements:** PHP 7.4+ with `ext-sqlite3`, `ext-curl`, `ext-json`, `ext-session`, `ext-mbstring`, `ext-dom`, `ext-xml`. Headless Chrome is optional and unlocks full SPA cloning. Local mode is for testing — camera, mic, and geo need HTTPS, so use a server deployment for live work.

</details>

<details>
<summary><b>Server deployment (HTTPS)</b></summary>

<br>

```bash
sudo bash deploy.sh
```

The wizard walks through server IP, admin credentials, and a free Let's Encrypt certificate (have your domain and email ready). **HTTPS is required** — camera, mic, and geolocation only work in a secure context.

```bash
# skip the wizard with flags
sudo bash deploy.sh --ip 1.2.3.4 --domain panel.example.com --email you@example.com
```

| Flag | Description |
|------|-------------|
| `--ip` | Server IP (auto-detected) |
| `--domain` | Domain for Let's Encrypt TLS |
| `--email` | Email for Let's Encrypt |
| `--php-port` | Internal PHP port (default 9874) |
| `--user` | Service user (default pershing) |
| `--uninstall` | Remove service + nginx config |

</details>

---

## Usage

**1.** Open **Targets**, enter a URL, pick payloads, and hit **Start agentic capture** (default). Agentic will classify the page and pick the right capture mode. &nbsp;→&nbsp; **2.** Send the generated link to your target. &nbsp;→&nbsp; **3.** Watch captures land under **Devices**, **Credentials**, **Captures**, **Audio**, and **Geo Data**.

See [`docs/MODES.md`](docs/MODES.md) for the full picture of **Agentic** vs
**Dynamic** and when to use each.

---

## Setting up Adaptive mode

New targets default to the **Agentic** engine (picks adaptive snapshot or live
proxy per target). The snapshot path uses a real Chromium under
[Loom](https://github.com/joshkar/loom) + WACZ record-and-replay to faithfully
capture SPAs, multi-step flows, and lazy-loaded content. One-time setup per
host:

```sh
# 1. Clone Loom as a sibling of this repo
git clone https://github.com/joshkar/loom.git ../loom

# 2. Install the adapter + Loom + Playwright Chromium
pershing-web/adapter/install.sh
```

Requirements: Python 3.12+ and [`uv`](https://docs.astral.sh/uv/) on `PATH`.
The script creates `pershing-web/adapter/.venv/`, installs the adapter and Loom
editable, pulls Playwright's Chromium (~500 MB, one-time), and runs the unit
tests. The panel auto-discovers the venv — no further configuration needed.

**For Agentic** you also need to configure an AI provider: open the panel →
click the ⚡ icon in the header → pick OpenRouter / OpenAI / Custom, paste a
key, hit **Test connection**. Nothing from this page ever leaves your host
except the test call itself. If you don't have (or don't want) an AI provider,
switch to **Dynamic** on the create form.

The legacy static **clone** mode is hidden from the create form but existing
clone-mode targets keep rendering.

---

<p align="center">
  <img src="https://api.star-history.com/svg?repos=joshkar/Pershing&type=Date" alt="Star History" width="650"/>
</p>

<p align="center">
  <img src="https://contrib.rocks/image?repo=joshkar/Pershing" alt="Contributors"/>
</p>

---

## Disclaimer

> **Pershing is provided strictly for authorized security testing, educational purposes, and security research.** By downloading, installing, or using this software, you acknowledge and agree to the following:
>
> - You will only use this tool on systems and individuals for which you have **explicit written authorization**.
> - The authors and contributors are **not responsible** for any misuse, damage, or illegal activity resulting from the use of this software.
> - Unauthorized access to computer systems, networks, webcams, microphones, or personal data is **illegal** in most jurisdictions and may result in severe criminal penalties.
> - You assume **full responsibility** for ensuring your use complies with all applicable local, state, national, and international laws.
> - This software is intended to demonstrate social engineering attack vectors so that organizations can **defend against them** — not to enable malicious activity.
>
> **If you are unsure whether your intended use is authorized and legal, do not use this software.**

---

<p align="center">
  <sub>Released under a <a href="LICENSE">Non-Commercial License</a>. Commercial use is prohibited.</sub>
</p>
