# Tetra-pi

Headless TETRA monitoring and audio distribution for Raspberry Pi.

## Goals
- Run on Raspberry Pi OS / Debian 13 without a desktop.
- Support RTL-SDR reception.
- Provide CLI controls and systemd service management.
- Route decoded audio independently to a local ALSA speaker and an Icecast 2.4+ mount.
- Keep receiver, decoder, audio routing, recording, and management modular.

## Status
Planning and upstream validation. No runtime implementation has been committed yet.

## Proposed CLI
```sh
tetra-pi start
tetra-pi stop
tetra-pi restart
tetra-pi status
tetra-pi config
tetra-pi logs
```

## Proposed stack
- Receiver: evaluate `tetra-rtlsdr`; GNU Radio 3.10 headless as fallback.
- Decoder: `osmo-tetra-sq5bpf-2` / `tetra-rx`.
- Signalling/call handling: Telive integration.
- Audio: PCM fan-out to ALSA and optional Icecast source encoder/client.
- Operations: systemd, logging, configuration validation, health checks.

## Docs
- [Architecture](docs/ARCHITECTURE.md)
- [Dependencies](docs/DEPENDENCIES.md)
- [Audio pipeline](docs/AUDIO-PIPELINE.md)
- [Roadmap](docs/ROADMAP.md)

## Upstream projects
- https://github.com/sq5bpf/telive-2
- https://github.com/sq5bpf/osmo-tetra-sq5bpf-2
- https://github.com/alphafox02/tetra-rtlsdr

## Legal and licensing
Use only for lawful reception of unencrypted communications or systems for which the operator is explicitly authorized. This project will not implement key recovery or unauthorized decryption. Verify each upstream component's license before bundling or copying source. The license status of the proposed `tetra-rtlsdr` frontend needs confirmation before vendoring.
