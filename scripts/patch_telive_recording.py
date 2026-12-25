#!/usr/bin/env python3
"""Apply/revert the REC-GSSI clear-TRA recorder patch to upstream telive.c."""

from __future__ import annotations

import argparse
from pathlib import Path

GLOBAL_OLD = """int ps_record=0;
int ps_mute=0;
int do_log=0;
int last_burst=0;"""
GLOBAL_NEW = """int ps_record=0;
int ps_mute=0;
int do_log=0;
int last_burst=0;

/* Tetra-pi automatic clear-TRA recording selection. */
char *rec_gssi_file=NULL;
unsigned int rec_gssi_values[2048];
int rec_gssi_count=0;
time_t rec_gssi_mtime=0;
long rec_gssi_mtime_nsec=0;
off_t rec_gssi_size=-1;
time_t rec_gssi_last_check=0;"""

STRUCT_OLD = """\tint play;
\tchar curfile[BUFLEN];
\tchar curfiletime[32];
\tuint16_t cid;"""
STRUCT_NEW = """\tint play;
\tchar curfile[BUFLEN];
\tchar curfiletime[32];
\tuint16_t rec_cid;
\tunsigned int rec_gssi;
\tuint16_t cid;"""

ARRAY_OLD = """#define MAXUS 64
struct usi ssis[MAXUS];"""
ARRAY_NEW = """#define MAXUS 64
struct usi ssis[MAXUS];

/* Reload the selected GSSI file atomically while Telive is running. */
unsigned int find_selected_gssi(int idx)
{
    struct stat st;
    FILE *file;
    char line[128];
    time_t now=time(NULL);
    int changed=0;
    int i,j;

    if ((!rec_gssi_file)||(idx<0)||(idx>=MAXUS)) return 0;
    if (now!=rec_gssi_last_check) {
        rec_gssi_last_check=now;
        if (stat(rec_gssi_file,&st)) {
            rec_gssi_count=0;
            rec_gssi_size=-1;
            return 0;
        }
        if ((st.st_mtime!=rec_gssi_mtime)||
            (st.st_size!=rec_gssi_size)||
            (st.st_mtim.tv_nsec!=rec_gssi_mtime_nsec)) changed=1;
        if (changed) {
            rec_gssi_count=0;
            file=fopen(rec_gssi_file,"r");
            if (file) {
                while ((rec_gssi_count<2048)&&fgets(line,sizeof(line),file)) {
                    char *endptr=NULL;
                    unsigned long value=strtoul(line,&endptr,10);
                    if ((endptr!=line)&&(value>0)&&(value<=0xffffff))
                        rec_gssi_values[rec_gssi_count++]=(unsigned int)value;
                }
                fclose(file);
            }
            rec_gssi_mtime=st.st_mtime;
            rec_gssi_mtime_nsec=st.st_mtim.tv_nsec;
            rec_gssi_size=st.st_size;
        }
    }
    for (i=0;i<3;i++) {
        if (!ssis[idx].ssi[i]) continue;
        for (j=0;j<rec_gssi_count;j++)
            if (ssis[idx].ssi[i]==rec_gssi_values[j]) return rec_gssi_values[j];
    }
    return 0;
}

/* Finalise only after idle fallback or when usage/CID/group identity changes.
 * A continuing stream refreshes ssi_time_rec and is never cut by duration. */
void finish_raw_recording(int idx)
{
    char final_name[BUFLEN];
    if ((idx<0)||(idx>=MAXUS)||(strlen(ssis[idx].curfile)==0)) return;
    if (access(ssis[idx].curfile,F_OK)==0) {
        snprintf(final_name,sizeof(final_name),
            "%s/traffic_%s_idx%i_callid%i_%i_%i_%i.out",
            outdir,ssis[idx].curfiletime,idx,ssis[idx].cid,
            ssis[idx].ssi[0],ssis[idx].ssi[1],ssis[idx].ssi[2]);
        if (rename(ssis[idx].curfile,final_name)!=0) {
            if ((verbose>0)&&(statuswin))
                wprintw(statuswin,"record rename failed: %s\\n",ssis[idx].curfile);
        }
    }
    ssis[idx].curfile[0]=0;
    ssis[idx].rec_cid=0;
    ssis[idx].rec_gssi=0;
}"""

ADD_CALL_OLD = """\tif ((verbose)&&(ssis[idx].cid)&&(ssis[idx].cid!=cid)) {
\t\twprintw(statuswin,"Overlapping CIDs for IDX:%i. Previous: %i (RX:%i)  Current: %i (RX:%i)\\n",idx,ssis[idx].cid,ssis[idx].lastrx,cid,rxid);
\t\tref=1;
\t}
\tssis[idx].cid=cid;"""
ADD_CALL_NEW = """\tif ((ssis[idx].cid)&&(ssis[idx].cid!=cid)) {
\t\t/* A different call identifier starts a new raw recording session. */
\t\tfinish_raw_recording(idx);
\t\tif ((verbose)&&(statuswin)) {
\t\t\twprintw(statuswin,"New call session on IDX:%i. Previous CID:%i Current CID:%i\\n",idx,ssis[idx].cid,cid);
\t\t\tref=1;
\t\t}
\t}
\tssis[idx].cid=cid;"""

TIMEOUT_OLD = """\tfor (i=0;i<MAXUS;i++) {
\t\tif ((strlen(ssis[i].curfile))&&(ssis[i].ssi_time_rec+rec_timeout<t)) {
\t\t\tsnprintf(tmpfile,sizeof(tmpfile),"%s/traffic_%s_idx%i_callid%i_%i_%i_%i.out",outdir,ssis[i].curfiletime,i,ssis[i].cid,ssis[i].ssi[0],ssis[i].ssi[1],ssis[i].ssi[2]);
\t\t\trename(ssis[i].curfile,tmpfile);
\t\t\tssis[i].curfile[0]=0;
\t\t\tssis[i].active=0;"""
TIMEOUT_NEW = """\tfor (i=0;i<MAXUS;i++) {
\t\tif ((strlen(ssis[i].curfile))&&(ssis[i].ssi_time_rec+rec_timeout<t)) {
\t\t\tfinish_raw_recording(i);
\t\t\tssis[i].active=0;"""

TRA_OLD = """\t\tif ((strlen(ssis[usage].curfile)==0)||(ssis[usage].ssi_time_rec+rec_timeout<tt)) {
\t\t\t/* either it has no name, or there was a timeout, 
\t\t\t * change the file name */
\t\t\tstrftime(ssis[usage].curfiletime,32,"%Y%m%d_%H%M%S",localtime(&tt));
\t\t\tsprintf(ssis[usage].curfile,"%s/traffic_%i.tmp",outdir,usage);
\t\t\tif (verbose>1) wprintw(statuswin,"newfile %s\\n",ssis[usage].curfile);
\t\t\tref=1;
\t\t}
\t\tif (strlen(ssis[usage].curfile))
\t\t{
\t\t\tif (ps_record) {\t
\t\t\t\tf=fopen(ssis[usage].curfile,"ab");
\t\t\t\tif (f) {
\t\t\t\t\tfwrite(c, 1, len, f);
\t\t\t\t\tfclose(f);
\t\t\t\t}
\t\t\t}
\t\t\tssis[usage].ssi_time_rec=tt;
\t\t}"""
TRA_NEW = """\t\t/* Rotate on call identity changes, not on a maximum call duration. */
\t\tif ((strlen(ssis[usage].curfile))&&ssis[usage].rec_cid&&
\t\t    ssis[usage].cid&&(ssis[usage].rec_cid!=ssis[usage].cid))
\t\t\tfinish_raw_recording(usage);
\t\tif ((strlen(ssis[usage].curfile))&&ssis[usage].rec_gssi&&
\t\t    (ssis[usage].rec_gssi!=find_selected_gssi(usage)))
\t\t\tfinish_raw_recording(usage);
\t\tif ((strlen(ssis[usage].curfile)==0)||(ssis[usage].ssi_time_rec+rec_timeout<tt)) {
\t\t\t/* A new file starts when TRA resumes after the idle fallback. */
\t\t\tstrftime(ssis[usage].curfiletime,32,"%Y%m%d_%H%M%S",localtime(&tt));
\t\t\tsnprintf(ssis[usage].curfile,sizeof(ssis[usage].curfile),"%s/traffic_%i.tmp",outdir,usage);
\t\t\tssis[usage].rec_cid=ssis[usage].cid;
\t\t\tssis[usage].rec_gssi=find_selected_gssi(usage);
\t\t\tif ((verbose>1)&&(statuswin)) wprintw(statuswin,"newfile %s\\n",ssis[usage].curfile);
\t\t\tref=1;
\t\t}
\t\tif (strlen(ssis[usage].curfile))
\t\t{
\t\t\tif ((!ssis[usage].rec_gssi)&&(find_selected_gssi(usage)))
\t\t\t\tssis[usage].rec_gssi=find_selected_gssi(usage);
\t\t\tif ((!ssis[usage].rec_cid)&&(ssis[usage].cid))
\t\t\t\tssis[usage].rec_cid=ssis[usage].cid;
\t\t\tif (ps_record || find_selected_gssi(usage)) {
\t\t\t\tf=fopen(ssis[usage].curfile,"ab");
\t\t\t\tif (f) {
\t\t\t\t\tfwrite(c, 1, len, f);
\t\t\t\t\tfclose(f);
\t\t\t\t}
\t\t\t}
\t\t\tssis[usage].ssi_time_rec=tt;
\t\t}"""

ENV_OLD = """\tif (getenv("TETRA_OUTDIR"))
\t{
\t\toutdir=getenv("TETRA_OUTDIR");
\t} else {
\t\toutdir=def_outdir;
\t}"""
ENV_NEW = """\tif (getenv("TETRA_OUTDIR"))
\t{
\t\toutdir=getenv("TETRA_OUTDIR");
\t} else {
\t\toutdir=def_outdir;
\t}
\trec_gssi_file=getenv("TETRA_REC_GSSI_FILE");"""

PATCHES = [
    (GLOBAL_OLD, GLOBAL_NEW),
    (STRUCT_OLD, STRUCT_NEW),
    (ARRAY_OLD, ARRAY_NEW),
    (ADD_CALL_OLD, ADD_CALL_NEW),
    (TIMEOUT_OLD, TIMEOUT_NEW),
    (TRA_OLD, TRA_NEW),
    (ENV_OLD, ENV_NEW),
]


def transform(source: str, *, reverse: bool = False) -> str:
    pairs = list(reversed(PATCHES)) if reverse else PATCHES
    updated = source
    for index, (old,new) in enumerate(pairs,start=1):
        if reverse:
            if new in updated:
                if updated.count(new) != 1:
                    raise ValueError(f"Telive source change {index}: patched fragment is ambiguous.")
                updated = updated.replace(new,old,1)
            elif old in updated:
                continue
            else:
                raise ValueError(f"Telive source change {index}: neither patched nor original fragment was found.")
        else:
            if new in updated:
                continue
            if updated.count(old) != 1:
                raise ValueError(
                    f"Telive source change {index}: expected one upstream fragment; "
                    "cannot apply safely."
                )
            updated = updated.replace(old,new,1)
    return updated


def patch_file(path: Path, *, reverse: bool = False) -> None:
    if not path.is_file() or path.name != "telive.c":
        raise ValueError(f"Expected an existing telive.c file: {path}")
    original = path.read_text(encoding="utf-8")
    updated = transform(original,reverse=reverse)
    if updated!=original:
        path.write_text(updated,encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("apply","reverse"))
    parser.add_argument("source",type=Path,help="path to upstream telive.c")
    args = parser.parse_args()
    try:
        patch_file(args.source,reverse=args.action=="reverse")
    except (OSError,ValueError) as exc:
        parser.error(str(exc))
    print(f"Telive REC GSSI recording patch {args.action}: {args.source}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
