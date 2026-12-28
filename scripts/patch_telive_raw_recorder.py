#!/usr/bin/env python3
"""Apply/revert the independent, clear-call GSSI raw ACELP recorder patch."""

from __future__ import annotations

import argparse
from pathlib import Path

MARKER = "/* TETRA-PI RAW ACELP RECORDER BEGIN */"

GLOBALS = r"""
/* TETRA-PI RAW ACELP RECORDER BEGIN */
static unsigned int tetra_rec_gssi[MAXUS];
static int tetra_rec_encr_known[MAXUS];
static int tetra_rec_encr_clear[MAXUS];
static unsigned int tetra_rec_cid[MAXUS];
static time_t tetra_rec_started[MAXUS];
static time_t tetra_rec_last_traffic[MAXUS];
static FILE *tetra_rec_file[MAXUS];
static char tetra_rec_tmp[MAXUS][BUFLEN];
static char tetra_rec_allowlist[BUFLEN]="/var/lib/tetra-pi/TETRA_rec_gssi.txt";
static char tetra_rec_directory[BUFLEN]="/var/lib/tetra-pi/raw-recordings";
static unsigned int tetra_rec_allowed_gssi[1024];
static int tetra_rec_allowed_count=0;
static time_t tetra_rec_last_reload=0;

static void tetra_rec_reload(time_t now)
{
    FILE *f;
    char line[64];
    char *end;
    unsigned long value;
    const char *path;
    const char *directory;
    if (tetra_rec_last_reload && now-tetra_rec_last_reload<1) return;
    tetra_rec_last_reload=now;
    path=getenv("TETRA_REC_GSSI_FILE");
    directory=getenv("TETRA_REC_DIR");
    if (path && *path) snprintf(tetra_rec_allowlist,sizeof(tetra_rec_allowlist),"%s",path);
    if (directory && *directory) snprintf(tetra_rec_directory,sizeof(tetra_rec_directory),"%s",directory);
    tetra_rec_allowed_count=0;
    f=fopen(tetra_rec_allowlist,"r");
    if (!f) return; /* fail closed */
    while (fgets(line,sizeof(line),f) && tetra_rec_allowed_count<1024) {
        value=strtoul(line,&end,10);
        if (end==line || value==0 || value>0xFFFFFF) continue;
        while (*end==' ' || *end=='\t' || *end=='\r' || *end=='\n') end++;
        if (*end) continue;
        tetra_rec_allowed_gssi[tetra_rec_allowed_count++]=(unsigned int)value;
    }
    fclose(f);
}

static int tetra_rec_is_allowed(unsigned int gssi,time_t now)
{
    int i;
    tetra_rec_reload(now);
    for (i=0;i<tetra_rec_allowed_count;i++)
        if (tetra_rec_allowed_gssi[i]==gssi) return 1;
    return 0;
}

static void tetra_rec_close(int usage)
{
    char ready[BUFLEN+16];
    if (usage<1 || usage>=MAXUS) return;
    if (!tetra_rec_file[usage]) return;
    fclose(tetra_rec_file[usage]);
    tetra_rec_file[usage]=NULL;
    if (tetra_rec_tmp[usage][0]) {
        snprintf(ready,sizeof(ready),"%s",tetra_rec_tmp[usage]);
        { char *suffix=strstr(ready,".raw.tmp"); if (suffix) strcpy(suffix,".raw.ready"); }
        if (rename(tetra_rec_tmp[usage],ready)!=0) {
            /* Leave the .tmp file untouched for recovery; never expose partial audio. */
        }
    }
    tetra_rec_tmp[usage][0]=0;
    tetra_rec_started[usage]=0;
    tetra_rec_last_traffic[usage]=0;
    tetra_rec_cid[usage]=0;
}

static void tetra_rec_maintenance(time_t now)
{
    int i;
    tetra_rec_reload(now);
    for (i=1;i<MAXUS;i++) {
        if (tetra_rec_file[i] &&
            (!tetra_rec_is_allowed(tetra_rec_gssi[i],now) ||
             now-tetra_rec_last_traffic[i]>=180))
            tetra_rec_close(i);
    }
}

static void tetra_rec_write(int usage,unsigned char *payload,int len,time_t now)
{
    char path[BUFLEN];
    unsigned int gssi;
    unsigned int cid;
    int path_len;
    if (usage<1 || usage>=MAXUS || len!=1380) return;
    gssi=tetra_rec_gssi[usage];
    cid=ssis[usage].cid;
    if (tetra_rec_file[usage] &&
        (tetra_rec_cid[usage]!=cid || now-tetra_rec_last_traffic[usage]>=180))
        tetra_rec_close(usage);
    if (!gssi || !tetra_rec_encr_known[usage] || !tetra_rec_encr_clear[usage]) {
        tetra_rec_close(usage);
        return;
    }
    if (!tetra_rec_is_allowed(gssi,now)) {
        tetra_rec_close(usage);
        return;
    }
    if (!tetra_rec_file[usage]) {
        tetra_rec_started[usage]=now;
        tetra_rec_cid[usage]=cid;
        path_len=snprintf(path,sizeof(path),"%.*s/gssi-%u_usage-%d_cid-%u_start-%ld.raw.tmp",
                          (int)sizeof(path)-96,tetra_rec_directory,gssi,usage,cid,(long)now);
        if (path_len<0 || (size_t)path_len>=sizeof(path)) return;
        snprintf(tetra_rec_tmp[usage],sizeof(tetra_rec_tmp[usage]),"%s",path);
        tetra_rec_file[usage]=fopen(tetra_rec_tmp[usage],"wb");
        if (!tetra_rec_file[usage]) {
            tetra_rec_tmp[usage][0]=0;
            return;
        }
    }
    if (fwrite(payload,1,(size_t)len,tetra_rec_file[usage])!=(size_t)len) {
        tetra_rec_close(usage);
        return;
    }
    tetra_rec_last_traffic[usage]=now;
}
/* TETRA-PI RAW ACELP RECORDER END */
"""

PARSING_VARS = """\tchar *sdsbegin;
\ttime_t tmptime;"""
PARSING_VARS_NEW = """\tchar *sdsbegin;
\tchar *encrptr;
\tchar *encrend;
\tlong encrvalue;
\ttime_t tmptime;"""

SETUP_OLD = """\tif (cmpfunc(func,"DSETUPDEC"))
\t{
\t\tif (usage) {
\t\t\taddssi(usage,ssi);"""
SETUP_NEW = """\tif (cmpfunc(func,"DSETUPDEC"))
\t{
\t\tif ((usage>0)&&(usage<MAXUS)&&(idtype==ADDR_TYPE_SSI_USAGE)) {
\t\t\t/* D-SETUP is the source of the group SSI for SSI/USAGE calls. */
\t\t\tif (tetra_rec_gssi[usage] && tetra_rec_gssi[usage]!=(unsigned int)ssi)
\t\t\t\ttetra_rec_close(usage);
\t\t\ttetra_rec_gssi[usage]=(unsigned int)ssi;
\t\t\ttetra_rec_encr_known[usage]=0;
\t\t\ttetra_rec_encr_clear[usage]=0;
\t\t\tencrptr=getptr(c,"ENCR:");
\t\t\tif (encrptr) {
\t\t\t\tencrvalue=strtol(encrptr,&encrend,10);
\t\t\t\tif (encrend!=encrptr) {
\t\t\t\t\ttetra_rec_encr_known[usage]=1;
\t\t\t\t\ttetra_rec_encr_clear[usage]=(encrvalue==0);
\t\t\t\t}
\t\t\t}
\t\t}
\t\tif (usage) {
\t\t\taddssi(usage,ssi);"""

CONNECT_OLD = """\tif (cmpfunc(func,"DCONNECTDEC"))
\t{
\t\taddssi(usage,ssi);"""
CONNECT_NEW = """\tif (cmpfunc(func,"DCONNECTDEC"))
\t{
\t\tif ((usage>0)&&(usage<MAXUS)&&(tetra_rec_gssi[usage])) {
\t\t\tencrptr=getptr(c,"ENCR:");
\t\t\tif (encrptr) {
\t\t\t\tencrvalue=strtol(encrptr,&encrend,10);
\t\t\t\tif (encrend!=encrptr) {
\t\t\t\t\ttetra_rec_encr_known[usage]=1;
\t\t\t\t\ttetra_rec_encr_clear[usage]=(encrvalue==0);
\t\t\t\t}
\t\t\t}
\t\t}
\t\taddssi(usage,ssi);"""

ACTUAL_SETUP_OLD = """\t\tif (cmpfunc(func,"D-SETUP"))
\t\t{
\t\t\taddssi(usage,ssi);
\t\t\tupdidx(usage);
\t\t}"""
ACTUAL_SETUP_NEW = """\t\tif (cmpfunc(func,"D-SETUP"))
\t\t{
\t\t\t/* Real Telive emits D-SETUP (not DSETUPDEC): capture the
\t\t\t * group GSSI and explicit clear/encrypted state here. */
\t\t\tif ((usage>0)&&(usage<MAXUS)) {
\t\t\t\tif (tetra_rec_gssi[usage] && tetra_rec_gssi[usage]!=(unsigned int)ssi)
\t\t\t\t\ttetra_rec_close(usage);
\t\t\t\ttetra_rec_gssi[usage]=(unsigned int)ssi;
\t\t\t\ttetra_rec_encr_known[usage]=0;
\t\t\t\ttetra_rec_encr_clear[usage]=0;
\t\t\t\tencrptr=getptr(c,"ENCR:");
\t\t\t\tif (encrptr) {
\t\t\t\t\tencrvalue=strtol(encrptr,&encrend,10);
\t\t\t\t\tif (encrend!=encrptr) {
\t\t\t\t\t\ttetra_rec_encr_known[usage]=1;
\t\t\t\t\t\ttetra_rec_encr_clear[usage]=(encrvalue==0);
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t\taddssi(usage,ssi);
\t\t\tupdidx(usage);
\t\t}"""

ACTUAL_CONNECT_OLD = """\t\tif (cmpfunc(func,"D-CONNECT"))
\t\t{
\t\t\taddssi(usage,ssi);
\t\t\tupdidx(usage);
\t\t}"""
ACTUAL_CONNECT_NEW = """\t\tif (cmpfunc(func,"D-CONNECT"))
\t\t{
\t\t\tif ((usage>0)&&(usage<MAXUS)&&(tetra_rec_gssi[usage])) {
\t\t\t\tencrptr=getptr(c,"ENCR:");
\t\t\t\tif (encrptr) {
\t\t\t\t\tencrvalue=strtol(encrptr,&encrend,10);
\t\t\t\t\tif (encrend!=encrptr) {
\t\t\t\t\t\ttetra_rec_encr_known[usage]=1;
\t\t\t\t\t\ttetra_rec_encr_clear[usage]=(encrvalue==0);
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t\taddssi(usage,ssi);
\t\t\tupdidx(usage);
\t\t}"""

RELEASE_OLD = """\tif (cmpfunc(func,"D-RELEASE"))
\t{
\t\t/* don't use releasessi for now, as we can have the same ssi """
RELEASE_NEW = """\tif (cmpfunc(func,"D-RELEASE"))
\t{
\t\tint tetra_rec_i;
\t\tif ((usage>0)&&(usage<MAXUS)) {
\t\t\ttetra_rec_close(usage);
\t\t\ttetra_rec_gssi[usage]=0;
\t\t\ttetra_rec_encr_known[usage]=0;
\t\t\ttetra_rec_encr_clear[usage]=0;
\t\t}
\t\t/* D-RELEASE normally carries IDX:000, so usage is 0 above.
\t\t * Close any active recording slot whose GSSI matches the release SSI. */
\t\tif (ssi>0) {
\t\t\tfor (tetra_rec_i=1; tetra_rec_i<MAXUS; tetra_rec_i++) {
\t\t\t\tif (tetra_rec_gssi[tetra_rec_i]==(unsigned int)ssi) {
\t\t\t\t\ttetra_rec_close(tetra_rec_i);
\t\t\t\t\ttetra_rec_gssi[tetra_rec_i]=0;
\t\t\t\t\ttetra_rec_encr_known[tetra_rec_i]=0;
\t\t\t\t\ttetra_rec_encr_clear[tetra_rec_i]=0;
\t\t\t\t}
\t\t\t}
\t\t}
\t\t/* don't use releasessi for now, as we can have the same ssi """

TIMEOUT_OLD = """\tfor (i=0;i<MAXUS;i++) {
\t\tif ((strlen(ssis[i].curfile))&&(ssis[i].ssi_time_rec+rec_timeout<t)) {"""
TIMEOUT_NEW = """\ttetra_rec_maintenance(t);
\tfor (i=0;i<MAXUS;i++) {
\t\tif ((strlen(ssis[i].curfile))&&(ssis[i].ssi_time_rec+rec_timeout<t)) {"""

TRAFFIC_OLD = """\tif ((strncmp((char *)buf,"TRA:",4)==0)&&(!ssis[usage].encr)) {"""
TRAFFIC_NEW = """\tif (strncmp((char *)buf,"TRA:",4)==0)
\t\ttetra_rec_write(usage,c,len,tt);
\tif ((strncmp((char *)buf,"TRA:",4)==0)&&(!ssis[usage].encr)) {"""

def apply(source: str) -> str:
    if MARKER in source:
        return source
    replacements = (
        ("struct usi ssis[MAXUS];", "struct usi ssis[MAXUS];\n" + GLOBALS),
        (PARSING_VARS, PARSING_VARS_NEW),
        (SETUP_OLD, SETUP_NEW),
        (ACTUAL_SETUP_OLD, ACTUAL_SETUP_NEW),
        (CONNECT_OLD, CONNECT_NEW),
        (ACTUAL_CONNECT_OLD, ACTUAL_CONNECT_NEW),
        (RELEASE_OLD, RELEASE_NEW),
        (TIMEOUT_OLD, TIMEOUT_NEW),
        (TRAFFIC_OLD, TRAFFIC_NEW),
    )
    for old, new in replacements:
        if old not in source:
            raise ValueError("Upstream telive.c tidak sepadan; patch dibatalkan tanpa menulis fail.")
        source = source.replace(old, new, 1)
    return source


def reverse(source: str) -> str:
    if MARKER not in source:
        return source
    start = source.index(MARKER)
    end_marker = "/* TETRA-PI RAW ACELP RECORDER END */"
    end = source.index(end_marker, start) + len(end_marker)
    suffix = source[end:]
    # GLOBALS contributes one trailing newline; preserve all original upstream spacing.
    if suffix.startswith("\n"):
        suffix = suffix[1:]
    source = source[:start].rstrip("\n") + suffix
    replacements = (
        (PARSING_VARS_NEW, PARSING_VARS),
        (SETUP_NEW, SETUP_OLD),
        (ACTUAL_SETUP_NEW, ACTUAL_SETUP_OLD),
        (CONNECT_NEW, CONNECT_OLD),
        (ACTUAL_CONNECT_NEW, ACTUAL_CONNECT_OLD),
        (RELEASE_NEW, RELEASE_OLD),
        (TIMEOUT_NEW, TIMEOUT_OLD),
        (TRAFFIC_NEW, TRAFFIC_OLD),
    )
    for new, old in replacements:
        if new not in source:
            raise ValueError("Telive raw-recorder patch tidak lengkap; reverse dibatalkan.")
        source = source.replace(new, old, 1)
    return source

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("apply", "reverse"))
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    original = args.source.read_text(encoding="utf-8")
    updated = apply(original) if args.action == "apply" else reverse(original)
    if updated != original:
        args.source.write_text(updated, encoding="utf-8")
    print(f"Telive raw ACELP recorder patch {args.action}: {args.source}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
