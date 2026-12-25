#!/usr/bin/env python3
"""Patch tetra-rtlsdr's optional waterfall for safe dashboard integration.

The receiver keeps its built-in FFT branch on the same IQ stream as the
TETRA demodulator. This patch makes FFT processing disabled by default,
adds a runtime enable switch and PPM control, reduces the FFT to 512 bins,
and binds the embedded HTTP server to loopback.

Usage:
    python3 patch_tetra_rtlsdr_waterfall.py apply /path/to/tetra-rtlsdr/web_server.c
    python3 patch_tetra_rtlsdr_waterfall.py reverse /path/to/tetra-rtlsdr/web_server.c
"""

from __future__ import annotations

import argparse
from pathlib import Path

BIND_ANY = "addr.sin_addr.s_addr = htonl(INADDR_ANY);"
BIND_LOOPBACK = "addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);"

PATCHES: dict[str, list[tuple[str, str]]] = {
    "spectrum.h": [
        (
            "#define SPECTRUM_NFFT   1024    /* FFT size for waterfall */",
            "#define SPECTRUM_NFFT   512     /* Lightweight FFT for dashboard waterfall */",
        ),
        (
            "    uint64_t        seq;            /* incremented on each update */\n",
            "    uint64_t        seq;            /* incremented on each update */\n"
            "    int             enabled;        /* runtime FFT switch; disabled by default */\n",
        ),
        (
            "int spectrum_get(spectrum_t *s, float *psd_out, uint64_t *last_seq);\n",
            "int spectrum_get(spectrum_t *s, float *psd_out, uint64_t *last_seq);\n"
            "void spectrum_set_enabled(spectrum_t *s, int enabled);\n"
            "int spectrum_is_enabled(spectrum_t *s);\n",
        ),
    ],
    "spectrum.c": [
        (
            "    s->seq       = 0;\n",
            "    s->seq       = 0;\n"
            "    s->enabled   = 0;\n",
        ),
        (
            "    /* Feed samples into the periodogram (this is fast, no locking needed\n"
            "     * because spgramcf is only touched from the demod thread) */\n"
            "    spgramcf_write((spgramcf)s->sg, (liquid_float_complex *)samples, (unsigned)n);\n",
            "    /* The web toggle gates the FFT branch without touching the decoder's\n"
            "     * IQ path. Only the demod thread accesses the periodogram itself. */\n"
            "    pthread_mutex_lock(&s->mutex);\n"
            "    int enabled = s->enabled;\n"
            "    pthread_mutex_unlock(&s->mutex);\n"
            "    if (!enabled) return;\n"
            "    spgramcf_write((spgramcf)s->sg, (liquid_float_complex *)samples, (unsigned)n);\n",
        ),
        (
            "    pthread_mutex_lock(&s->mutex);\n"
            "    s->active = next;\n"
            "    s->seq++;\n"
            "    pthread_cond_signal(&s->updated);\n"
            "    pthread_mutex_unlock(&s->mutex);\n",
            "    pthread_mutex_lock(&s->mutex);\n"
            "    if (s->enabled) {\n"
            "        s->active = next;\n"
            "        s->seq++;\n"
            "        pthread_cond_signal(&s->updated);\n"
            "    }\n"
            "    pthread_mutex_unlock(&s->mutex);\n",
        ),
        (
            "    while (s->seq == *last_seq && !s->shutdown)\n"
            "        pthread_cond_wait(&s->updated, &s->mutex);\n"
            "\n"
            "    if (s->shutdown) {\n"
            "        pthread_mutex_unlock(&s->mutex);\n"
            "        return -1;\n"
            "    }\n",
            "    while (s->seq == *last_seq && !s->shutdown && s->enabled)\n"
            "        pthread_cond_wait(&s->updated, &s->mutex);\n"
            "\n"
            "    if (s->shutdown) {\n"
            "        pthread_mutex_unlock(&s->mutex);\n"
            "        return -1;\n"
            "    }\n"
            "    if (!s->enabled) {\n"
            "        pthread_mutex_unlock(&s->mutex);\n"
            "        return 1;\n"
            "    }\n",
        ),
        (
            "    pthread_mutex_unlock(&s->mutex);\n"
            "    return 0;\n"
            "}\n",
            "    pthread_mutex_unlock(&s->mutex);\n"
            "    return 0;\n"
            "}\n"
            "\n"
            "void spectrum_set_enabled(spectrum_t *s, int enabled) {\n"
            "    if (!s) return;\n"
            "    pthread_mutex_lock(&s->mutex);\n"
            "    s->enabled = enabled ? 1 : 0;\n"
            "    pthread_cond_broadcast(&s->updated);\n"
            "    pthread_mutex_unlock(&s->mutex);\n"
            "}\n"
            "\n"
            "int spectrum_is_enabled(spectrum_t *s) {\n"
            "    if (!s) return 0;\n"
            "    pthread_mutex_lock(&s->mutex);\n"
            "    int enabled = s->enabled;\n"
            "    pthread_mutex_unlock(&s->mutex);\n"
            "    return enabled;\n"
            "}\n",
        ),
    ],
    "dqpsk_demod.c": [
        (
            "spectrum_push(d->spectrum, d->conv_buf, n_raw, d->rssi_db, 8);",
            "spectrum_push(d->spectrum, d->conv_buf, n_raw, d->rssi_db, 14);",
        ),
    ],
    "rtlsdr_source.h": [
        (
            "int rtlsdr_src_set_gain(rtlsdr_src_t *s, int gain_tenths);\n",
            "int rtlsdr_src_set_gain(rtlsdr_src_t *s, int gain_tenths);\n"
            "int rtlsdr_src_set_ppm(rtlsdr_src_t *s, int ppm);\n",
        ),
    ],
    "rtlsdr_source.c": [
        (
            "    uint32_t         freq;\n",
            "    uint32_t         freq;\n"
            "    int              ppm;\n",
        ),
        (
            "    s->freq        = freq;\n",
            "    s->freq        = freq;\n"
            "    s->ppm         = ppm;\n",
        ),
        (
            "int rtlsdr_src_set_agc(rtlsdr_src_t *s, int enable) {\n",
            "int rtlsdr_src_set_ppm(rtlsdr_src_t *s, int ppm) {\n"
            "    if (!s || !s->dev) return -1;\n"
            "    int rc = rtlsdr_set_freq_correction(s->dev, ppm);\n"
            "    if (rc == 0) {\n"
            "        s->ppm = ppm;\n"
            "        fprintf(stderr, \"[rtlsdr] PPM correction: %d\\n\", ppm);\n"
            "    }\n"
            "    return rc;\n"
            "}\n"
            "\n"
            "int rtlsdr_src_set_agc(rtlsdr_src_t *s, int enable) {\n",
        ),
    ],
    "rtltcp_source.h": [
        (
            "int rtltcp_src_set_gain(rtltcp_src_t *s, int gain_tenths);\n",
            "int rtltcp_src_set_gain(rtltcp_src_t *s, int gain_tenths);\n"
            "int rtltcp_src_set_ppm(rtltcp_src_t *s, int ppm);\n",
        ),
    ],
    "rtltcp_source.c": [
        (
            "int rtltcp_src_set_agc(rtltcp_src_t *s, int enable) {\n",
            "int rtltcp_src_set_ppm(rtltcp_src_t *s, int ppm) {\n"
            "    if (!s) return -1;\n"
            "    return send_cmd(s->sock_fd, RTLTCP_CMD_SET_PPM, (uint32_t)ppm);\n"
            "}\n"
            "\n"
            "int rtltcp_src_set_agc(rtltcp_src_t *s, int enable) {\n",
        ),
    ],
    "web_server.h": [
        (
            "                                 uint32_t target_freq, float freq_offset);\n",
            "                                 uint32_t target_freq, float freq_offset,\n"
            "                                  float initial_gain_db, int initial_ppm);\n",
        ),
    ],
    "web_server.c": [
        (BIND_ANY, BIND_LOOPBACK),
        (
            '"const NFFT=1024,ROWS=300;\\n"',
            '"const NFFT=512,ROWS=180;\\n"',
        ),
        (
            "    float            gain_db;       /* current gain */\n",
            "    float            gain_db;       /* current gain */\n"
            "    int              ppm;           /* current RTL-SDR frequency correction */\n",
        ),
        (
            "            if (spectrum_get(spectrum, psd, &last_seq) < 0) break;\n",
            "            int spectrum_rc = spectrum_get(spectrum, psd, &last_seq);\n"
            "            if (spectrum_rc < 0) break;\n"
            "            if (spectrum_rc > 0) {\n"
            "                if (send_str(fd, \": paused\\n\\n\") < 0) break;\n"
            "                usleep(250000);\n"
            "                continue;\n"
            "            }\n",
        ),
        (
            "                 \"{\\\"freq\\\":%u,\\\"gain\\\":%.1f,\\\"offset\\\":%.0f,\\\"rssi\\\":%.1f,\"\n"
            "                 \"\\\"multi\\\":%s,\\\"channels\\\":%d,\\\"max_channels\\\":%d,\"\n"
            "                 \"\\\"scanning\\\":%s}\",\n"
            "                 ws->target_freq, ws->gain_db, ws->freq_offset,\n"
            "                 spectrum ? spectrum->rssi_db : 0.0f,\n"
            "                 ws->chmgr ? \"true\" : \"false\", nch, maxch,\n"
            "                 scanning ? \"true\" : \"false\");",
            "                 \"{\\\"freq\\\":%u,\\\"gain\\\":%.1f,\\\"offset\\\":%.0f,\\\"ppm\\\":%d,\\\"rssi\\\":%.1f,\"\n"
            "                 \"\\\"waterfall_enabled\\\":%s,\\\"multi\\\":%s,\\\"channels\\\":%d,\\\"max_channels\\\":%d,\"\n"
            "                 \"\\\"scanning\\\":%s}\",\n"
            "                 ws->target_freq, ws->gain_db, ws->freq_offset, ws->ppm,\n"
            "                 spectrum ? spectrum->rssi_db : 0.0f,\n"
            "                 spectrum_is_enabled(spectrum) ? \"true\" : \"false\",\n"
            "                 ws->chmgr ? \"true\" : \"false\", nch, maxch,\n"
            "                 scanning ? \"true\" : \"false\");",
        ),
        (
            "    /* --- POST /api/gain --- */\n",
            "    /* --- POST /api/waterfall --- */\n"
            "    else if (is_post && strncmp(req + 5, \"/api/waterfall\", 14) == 0) {\n"
            "        int supplied = strstr(body, \"enabled=\") != NULL;\n"
            "        double enabled_value = parse_form_value(body, \"enabled\");\n"
            "        int ok = supplied && spectrum &&\n"
            "                 (enabled_value == 0.0 || enabled_value == 1.0);\n"
            "        if (ok) spectrum_set_enabled(spectrum, enabled_value != 0.0);\n"
            "        char json[96];\n"
            "        snprintf(json, sizeof(json), \"{\\\"ok\\\":%s,\\\"enabled\\\":%s}\",\n"
            "                 ok ? \"true\" : \"false\",\n"
            "                 spectrum_is_enabled(spectrum) ? \"true\" : \"false\");\n"
            "        send_json(fd, json);\n"
            "    }\n"
            "\n"
            "    /* --- POST /api/ppm --- */\n"
            "    else if (is_post && strncmp(req + 5, \"/api/ppm\", 8) == 0) {\n"
            "        int supplied = strstr(body, \"ppm=\") != NULL;\n"
            "        double ppm_value = parse_form_value(body, \"ppm\");\n"
            "        int ok = supplied && ppm_value >= -200 && ppm_value <= 200 &&\n"
            "                 (ws->src || ws->tcp);\n"
            "        if (ok) {\n"
            "            pthread_mutex_lock(&ws->lock);\n"
            "            int ppm = (int)ppm_value;\n"
            "            int rc = ws->tcp ? rtltcp_src_set_ppm(ws->tcp, ppm)\n"
            "                             : rtlsdr_src_set_ppm(ws->src, ppm);\n"
            "            if (rc == 0) ws->ppm = ppm;\n"
            "            else ok = 0;\n"
            "            pthread_mutex_unlock(&ws->lock);\n"
            "        }\n"
            "        char json[64];\n"
            "        snprintf(json, sizeof(json), \"{\\\"ok\\\":%s,\\\"ppm\\\":%d}\",\n"
            "                 ok ? \"true\" : \"false\", ws->ppm);\n"
            "        send_json(fd, json);\n"
            "    }\n"
            "\n"
            "    /* --- POST /api/gain --- */\n",
        ),
        (
            "                                 uint32_t target_freq, float freq_offset) {\n",
            "                                 uint32_t target_freq, float freq_offset,\n"
            "                                  float initial_gain_db, int initial_ppm) {\n",
        ),
        (
            "    ws->gain_db     = 32.0f;\n",
            "    ws->gain_db     = initial_gain_db;\n"
            "    ws->ppm         = initial_ppm;\n",
        ),
    ],
    "main.c": [
        (
            "        web = web_server_create(web_port, spectrum, src.local,\n"
            "                                target_freq, freq_offset);",
            "        web = web_server_create(web_port, spectrum, src.local,\n"
            "                                target_freq, freq_offset, gain_db, ppm);",
        ),
    ],
}

def _replace_once(text: str, old: str, new: str, label: str, *, reverse: bool = False) -> str:
    # Some patches add a line immediately after the old anchor, so the old
    # fragment remains a substring of the patched block. Check the full block
    # first, rather than relying on absence of the old fragment.
    if reverse:
        if new in text:
            if text.count(new) != 1:
                raise ValueError(f"{label}: patched fragment is ambiguous.")
            return text.replace(new, old, 1)
        if old in text:
            return text
        raise ValueError(f"{label}: neither patched nor original fragment was found.")

    if new in text:
        return text
    if text.count(old) != 1:
        raise ValueError(
            f"{label}: expected exactly one upstream source fragment; "
            "upstream source may have changed. No partial patch will be written."
        )
    return text.replace(old, new, 1)


def patch_tree(root: Path, *, reverse: bool = False) -> None:
    """Patch or reverse all required upstream files, writing only after validation."""
    updates: dict[Path, str] = {}
    for relative, changes in PATCHES.items():
        path = root / relative
        if not path.is_file():
            raise ValueError(f"Required upstream file missing: {path}")
        text = path.read_text(encoding="utf-8")
        ordered = list(reversed(changes)) if reverse else changes
        for index, (old, new) in enumerate(ordered, start=1):
            text = _replace_once(
                text, old, new, f"{relative} change {index}", reverse=reverse
            )
        updates[path] = text

    # Validate every file first; only then write, avoiding half-patched trees.
    for path, text in updates.items():
        path.write_text(text, encoding="utf-8")


def apply(text: str) -> str:
    """Compatibility helper retained for callers that only patch web_server.c."""
    return _replace_once(text, BIND_ANY, BIND_LOOPBACK, "loopback bind")


def reverse(text: str) -> str:
    """Compatibility helper retained for callers that only reverse web_server.c."""
    return _replace_once(text, BIND_ANY, BIND_LOOPBACK, "loopback bind", reverse=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("apply", "reverse"))
    parser.add_argument("source", type=Path, help="path to upstream web_server.c")
    args = parser.parse_args()

    source = args.source
    if not source.is_file() or source.name != "web_server.c":
        parser.error(f"expected an existing web_server.c path: {source}")

    try:
        patch_tree(source.parent, reverse=args.action == "reverse")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"{args.action}: optional waterfall runtime controls in {source.parent}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
