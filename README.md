# SECUR-EU Platform

A unified cybersecurity dashboard integrating offensive and defensive security tools into a single platform. Built for the SECUR-EU project to provide security teams with centralized visibility across threat intelligence, vulnerability assessment, intrusion detection, and network monitoring.

## Architecture

```
                          ┌─────────────────────────────┐
                          │      Next.js Dashboard       │
                          │        (port 3000)           │
                          └──────────┬──────────────────┘
                                     │
              ┌──────────────────────┼──────────────────────┐
              │                      │                      │
     ┌────────▼────────┐   ┌────────▼────────┐   ┌────────▼────────┐
     │  CTI Services    │   │ Defensive Sec   │   │ Offensive Sec   │
     │                  │   │                 │   │                 │
     │ - Dark Web Intel │   │ - SIEM (SEUXDR) │   │ - Pentest Suite │
     │ - Red Flags (AD) │   │ - DTM Traffic   │   │ - SSL Checker   │
     │ - VSP Scoring    │   │ - SQS Botnet    │   │                 │
     └─────────────────┘   └─────────────────┘   └─────────────────┘
```

## Features

### Cyber Threat Intelligence (CTI)
- **Dark Web Monitoring** — Automated scanning of dark web sources for leaked credentials and organizational mentions
- **Red Flags (Log Anomaly Detection)** — AI-powered log analysis using LLM models to detect anomalous patterns
- **Vulnerability Score Prediction (VSP)** — ML-based CVSS score prediction from vulnerability descriptions using NLP

### Defensive Security
- **SIEM Dashboard (SEUXDR)** — Host-based intrusion detection powered by Wazuh, with agent management, alert monitoring, and organization-level visibility
- **Data Traffic Monitoring (DTM)** — Network traffic analysis via Suricata with Kafka-based ingestion pipeline
- **Anomaly Detection** — Statistical anomaly detection on network traffic patterns
- **Botnet Detection (SQS)** — sFlow-based botnet detection with OpenSearch analytics

### Offensive Security
- **Pentest Suite** — Automated penetration testing with Nmap, OWASP ZAP, and Metasploit
- **SSL/TLS Checker** — Certificate validation and security assessment

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Frontend | Next.js 15, React 19, Tailwind CSS, Recharts |
| Auth | JWT + bcrypt, MongoDB |
| SIEM | Wazuh (OpenSearch), Go API server, mTLS agents |
| Traffic | Suricata, Kafka, Logstash, Spring Boot (Java 17) |
| Botnet | sFlow, OpenSearch, Logstash, FastAPI |
| ML/AI | Flask, scikit-learn, NLTK, Ollama |
| Pentest | Go server, Nmap, ZAP, Metasploit (Docker) |
| Infra | Docker Compose, PostgreSQL, MongoDB, Kafka |

## Prerequisites

- Ubuntu 22.04 / 24.04 LTS or Debian 12 (bookworm) and newer
- **20 GB RAM minimum, 32 GB recommended.** Wazuh's installer briefly co-runs the
  indexer (1.5 GB JVM heap), the manager, and the dashboard alongside two more
  Spring Boot apps (DTM, AD) — ~10 GB peak during first install. 16 GB hosts
  routinely OOM-kill networking during Wazuh init. 32 GB gives comfortable
  headroom for query bursts and Wazuh re-init on container recreate.
- 4 vCPUs minimum
- 50 GB disk space
- SSH access with passwordless `sudo`

### Networking notes for VirtualBox / multi-NIC hosts

The installer auto-detects the server IP via `hostname -I`, which on
VirtualBox returns the **NAT** address (10.0.2.x) — that address only exists
inside the VM. Pass the host-reachable IP explicitly so the frontend `.env`
and SEUXDR's TLS cert SAN match the address operators actually use:

```bash
sudo SERVER_IP=<host-only-ip> ./install.sh
```

If the platform also needs to receive packets for Suricata/tshark (DTM
network monitoring), set `CAPTURE_INTERFACE` to the interface that sees the
target traffic — typically the host-only adapter (`enp0s8`) on VirtualBox,
because VirtualBox NAT (slirp) does not expose raw packets to af-packet:

```bash
sudo SERVER_IP=192.168.56.10 CAPTURE_INTERFACE=enp0s8 ./install.sh
```

## Deployment

`./install.sh` is the only supported install path. It provisions dependencies,
generates per-deployment secrets, builds the frontend, writes the systemd units
and starts all ten service groups.

The Ansible playbook that used to be documented here (`deploy.yml`,
`inventory.yml.example`, `vars.yml.example`) has been removed. It had not been
touched since the initial release while `install.sh` was iterated 21 times, and
it could not produce a working install: it never built the pentest binary (it
tested for a `main.go` that does not exist — the entrypoint is `server/server.go`),
it had no Maven step at all, so both Java applications started with `-jar`
against a path that was never built, it had no secret-generation step, so its
`MONGODB_URI` could never match the generated password, and its
`TimeoutStartSec` was short enough to have systemd kill the install part-way
through. Maintaining it meant keeping ~400 lines of `install.sh` logic correct in
a second, untested dialect.

## Manual Installation

If you prefer to set up manually:

```bash
# Install dependencies
apt install -y docker.io nodejs npm default-jdk golang-go

# Copy platform to /opt
cp -r . /opt/secur-eu/

# Configure frontend
cd /opt/secur-eu/frontend
cp local.env .env    # edit with your server IP
npm ci && npm run build

# Start backend (all 10 service groups)
cd /opt/secur-eu/backend
chmod +x start.sh stop.sh
./start.sh

# Start frontend
cd /opt/secur-eu/frontend
npm start -- -p 3000
```

## Services Overview

After deployment, the following services are running:

| Service | Port | Description |
|---------|------|-------------|
| Dashboard | 3000 | Next.js web interface |
| SEUXDR Manager | 8443 (HTTPS) | SIEM/HIDS API server |
| SSL Checker | 5000 | TLS certificate analysis |
| Pentest | 3001 | Penetration testing API |
| VSP | 5002 | Vulnerability score prediction |
| Dark Web | 8001 | Dark web monitoring API |
| Red Flags | 8002 | Log anomaly detection |
| DTM | 8087 | Data traffic monitoring |
| Anomaly Detection | 5001 | Network anomaly detection |
| SQS (Botnet) | 8000 | Botnet detection API |
| OpenSearch | 9200 | Search and analytics engine |
| Kafka | 9092 | Message broker |
| MongoDB | 27017 | Dashboard auth database |
| PostgreSQL | 8432 | DTM/AD shared database |

## Managing Services

```bash
# Systemd services (after Ansible deployment)
sudo systemctl start|stop|status secureu-backend
sudo systemctl start|stop|status secureu-frontend

# View logs
journalctl -u secureu-frontend -f
journalctl -u secureu-backend -f

# Manual start/stop
cd /opt/secur-eu/backend
./start.sh    # starts all 10 backend service groups
./stop.sh     # gracefully stops everything
```

## Project Structure

```
secureu-platform/
├── install.sh                # The supported installer
├── run-tests.sh              # Runs every test suite
│
├── frontend/                 # Next.js dashboard
│   ├── app/                  # Pages and API routes
│   │   ├── api/              # Backend proxy routes
│   │   ├── defsec/           # Defensive security pages
│   │   ├── cti/              # Threat intelligence pages
│   │   ├── offsec/           # Offensive security pages
│   │   └── ...
│   ├── components/           # React components
│   │   ├── siem/             # SIEM Dashboard
│   │   ├── darkweb/          # Dark Web monitoring
│   │   ├── cti/              # VSP, Red Flags
│   │   ├── dtmad/            # Traffic monitoring
│   │   ├── sqs/              # Botnet detection
│   │   └── ...
│   └── lib/                  # Auth, DB utilities
│
└── backend/                  # Microservices
    ├── start.sh              # Start all services
    ├── stop.sh               # Stop all services
    ├── seuxdr/               # SIEM/HIDS (Wazuh + Go)
    ├── dtmad/                # DTM + Anomaly Detection (Java)
    ├── sqs/                  # Botnet detection (FastAPI)
    ├── darkweb/              # Dark web backend
    ├── redflags/             # Log anomaly (Ollama)
    ├── vsp/                  # Vulnerability scoring (Flask)
    ├── pentest/              # Pentest suite (Go)
    └── sslchecker/           # SSL checker (Flask)
```

## Screenshots

### SIEM Dashboard
![SIEM Dashboard](frontend/printscreens/siem--dashboard-page.png)

### SIEM Stats & Alerts
![Stats Cards](frontend/printscreens/siem--stats-cards.png)

### Agent Management
![Agents Tab](frontend/printscreens/siem--agents-tab.png)

### Security Alerts
![Alerts Tab](frontend/printscreens/siem--alerts-tab.png)

### Defensive Solutions
![Defensive Solutions](frontend/printscreens/siem--defsec-landing.png)

## License

Copyright 2026 The SECUR-EU Consortium.

The SECUR-EU Platform is free and open source software, licensed under the
[Apache License, Version 2.0](LICENSE). You may use, modify and redistribute it,
including in commercial and closed-source products, provided you keep the licence
and copyright notice and state any changes you made. The licence includes an
express patent grant from every contributor. The software is provided "AS IS",
without warranty or condition of any kind.

Any organisation — including any small or medium-sized enterprise — may download
and run the platform from <https://github.com/SecureEU/secureu-platform> at no
cost. There is no licence key, registration or per-seat fee.

What is licensed here is the platform itself: the dashboard, the backend services,
the orchestration layer and the installer. The security tools the platform drives
(nmap, OWASP ZAP, the Metasploit Framework, Wazuh, OpenSearch, Logstash) are not
redistributed with it — they are fetched at install or scan time from their own
publishers and remain under their own licences. See [NOTICE](NOTICE) for the list.

Developed as part of the SECUR-EU project, co-funded by the European Union under
the Digital Europe Programme (DIGITAL-ECCC-2022-101020560).
