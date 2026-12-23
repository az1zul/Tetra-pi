#!/usr/bin/env python3
"""Apply/revert the Tetra-pi stereo2 transport patch to upstream telive.c."""

from __future__ import annotations

import argparse
from pathlib import Path

OLD_POPEN = """/* reopen a pipe to tplay */
void do_popen() {
\tif (playingfp) pclose(playingfp);
\tplayingfp=popen("tplay >/dev/null 2>&1","w");
\tif (!playingfp) {
\t\twprintw(statuswin,"PLAYBACK PROBLEM!! (fix tplay)\\n");
\t\tplayingfp=NULL;
\t\tcurplayingidx=0;
\t}
\tif (vbuf) setvbuf(playingfp,NULL,_IONBF,1);
}
"""

NEW_POPEN = """/* Tetra-pi stereo2 sends every eligible TRA usage to an independent decoder. */
static int audio_multi_mode(void)
{
\tconst char *mode=getenv("TETRA_AUDIO_MODE");
\treturn ((mode)&&(strcmp(mode,"stereo2")==0));
}

/* reopen a pipe to tplay */
void do_popen() {
\tconst char *command;
\tif (playingfp) pclose(playingfp);
\tcommand=audio_multi_mode() ? "tplay --multi >/dev/null 2>&1" : "tplay >/dev/null 2>&1";
\tplayingfp=popen(command,"w");
\tif (!playingfp) {
\t\twprintw(statuswin,"PLAYBACK PROBLEM!! (fix tplay)\\n");
\t\tplayingfp=NULL;
\t\tcurplayingidx=0;
\t}
\tif ((vbuf)&&(playingfp)) setvbuf(playingfp,NULL,_IONBF,1);
}
"""

OLD_PLAYBACK = """\t\tfindtoplay(0);
\t\tif ((curplayingidx)&&(curplayingidx==usage)) {
\t\t\tif (!matchidx(usage)) {
\t\t\t\tssis[curplayingidx].active=0;
\t\t\t\tssis[curplayingidx].play=0;
\t\t\t\tif (verbose>0) wprintw(statuswin,"STOP PLAYING %i\\n",curplayingidx);
\t\t\t\tupdidx(curplayingidx);
\t\t\t\tcurplayingidx=0;
\t\t\t\tfindtoplay(curplayingidx+1);
\t\t\t\tref=1;
\t\t\t\treturn(0);
\t\t\t}
\t\t\tssis[usage].play=1;
\t\t\tif (!ps_mute)\t{
\t\t\t\tif (!ferror(playingfp)) {
\t\t\t\t\tfwrite(c,1,len,playingfp);
\t\t\t\t\tfflush(playingfp);
\t\t\t\t} else {
\t\t\t\t\twprintw(statuswin,"PLAYBACK PROBLEM!! (fix tplay)\\n");
\t\t\t\t\tplayingfp=NULL;
\t\t\t\t\tcurplayingidx=0;
\t\t\t\t}
\t\t\t}
\t\t\tcurplayingtime=time(0);
\t\t\tcurplayingticks=0;
\t\t\tupdidx(usage);
\t\t\tref=1;
\t\t}
"""

NEW_PLAYBACK = """\t\tif (audio_multi_mode()) {
\t\t\t/* TPA1: magic[4], usage[1], payload length[2] (big-endian), TRA[1380]. */
\t\t\tif ((!ps_mute)&&(matchidx(usage))) {
\t\t\t\tunsigned char header[7]={'T','P','A','1',(unsigned char)usage,
\t\t\t\t\t(unsigned char)((len>>8)&0xff),(unsigned char)(len&0xff)};
\t\t\t\tif ((!playingfp)||(ferror(playingfp))) do_popen();
\t\t\t\tif ((playingfp)&&(!ferror(playingfp))) {
\t\t\t\t\tif ((fwrite(header,1,sizeof(header),playingfp)!=sizeof(header))||
\t\t\t\t\t    (fwrite(c,1,len,playingfp)!=(size_t)len)) {
\t\t\t\t\t\twprintw(statuswin,"STEREO PLAYBACK PIPE ERROR\\n");
\t\t\t\t\t} else {
\t\t\t\t\t\tfflush(playingfp);
\t\t\t\t\t\tssis[usage].play=1;
\t\t\t\t\t\tupdidx(usage);
\t\t\t\t\t\tref=1;
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t} else {
\t\t\tfindtoplay(0);
\t\t\tif ((curplayingidx)&&(curplayingidx==usage)) {
\t\t\t\tif (!matchidx(usage)) {
\t\t\t\t\tssis[curplayingidx].active=0;
\t\t\t\t\tssis[curplayingidx].play=0;
\t\t\t\t\tif (verbose>0) wprintw(statuswin,"STOP PLAYING %i\\n",curplayingidx);
\t\t\t\t\tupdidx(curplayingidx);
\t\t\t\t\tcurplayingidx=0;
\t\t\t\t\tfindtoplay(curplayingidx+1);
\t\t\t\t\tref=1;
\t\t\t\t\treturn(0);
\t\t\t\t}
\t\t\t\tssis[usage].play=1;
\t\t\t\tif (!ps_mute)\t{
\t\t\t\t\tif (!ferror(playingfp)) {
\t\t\t\t\t\tfwrite(c,1,len,playingfp);
\t\t\t\t\t\tfflush(playingfp);
\t\t\t\t\t} else {
\t\t\t\t\t\twprintw(statuswin,"PLAYBACK PROBLEM!! (fix tplay)\\n");
\t\t\t\t\t\tplayingfp=NULL;
\t\t\t\t\t\tcurplayingidx=0;
\t\t\t\t\t}
\t\t\t\t}
\t\t\t\tcurplayingtime=time(0);
\t\t\t\tcurplayingticks=0;
\t\t\t\tupdidx(usage);
\t\t\t\tref=1;
\t\t\t}
\t\t}
"""

def transform(source: str, reverse: bool = False) -> str:
    pairs = (
        (OLD_POPEN, NEW_POPEN),
        (OLD_PLAYBACK, NEW_PLAYBACK),
    )
    if reverse:
        pairs = tuple((new, old) for old, new in pairs)
    updated = source
    for old, new in pairs:
        if old in updated:
            updated = updated.replace(old, new, 1)
        elif new in updated:
            continue
        else:
            action = "reverse" if reverse else "apply"
            raise ValueError(f"Telive source tidak sepadan; gagal {action} stereo2 patch.")
    return updated


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("apply", "reverse"))
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    source = args.source.read_text(encoding="utf-8")
    updated = transform(source, reverse=args.action == "reverse")
    if updated != source:
        args.source.write_text(updated, encoding="utf-8")
    print(f"Telive stereo2 patch {args.action}: {args.source}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
