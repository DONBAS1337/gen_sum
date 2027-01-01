"""Optional additive patch for the user-supplied Wayward ImageGen v0.1.0.
Changes only the orientation of SES CG jobs, leaving the Wayward default alone.
Run while the service is stopped. Original files are saved alongside the sources.
"""
import argparse
from pathlib import Path

EDITS={
 'src/comfy/workflows/index.ts':[
  ('  dimensions?: string','  dimensions?: string\n  landscape?: boolean'),
  ('invert: overrides?.dimensions ? true : false,','invert: overrides?.dimensions ? !overrides.landscape : false,')],
 'src/comfy/pictureSize.ts':[
  ('export interface RenderAsked extends SizeAsked {','export interface RenderAsked extends SizeAsked {\n  imageType?: string'),
  ('dimensions: resolveDimensions(asked),','dimensions: resolveDimensions(asked),\n    landscape: asked.imageType === \'ses-cg\',')],
 'src/routes/catalogue.ts':[
  ("capabilities: videoEnabled(config) ? ['video'] : [],","capabilities: videoEnabled(config) ? ['video', 'ses-cg-landscape'] : ['ses-cg-landscape'],")],
}

def patch(root):
    prepared=[]
    for name,pairs in EDITS.items():
        p=Path(root)/name; original=p.read_bytes();s=original.decode('utf-8');newline='\r\n' if '\r\n' in s else '\n'
        changed=s
        for old,new in pairs:
            old=old.replace('\n',newline);new=new.replace('\n',newline)
            if new in changed:continue
            if changed.count(old)!=1:raise ValueError('Unexpected version: '+name)
            changed=changed.replace(old,new,1)
        if changed!=s:
            backup=p.with_suffix(p.suffix+'.ses-cg.bak')
            if backup.exists():raise ValueError('Backup already exists: '+name)
            prepared.append((p,backup,original,changed.encode('utf-8')))
    done=[]
    try:
        for p,b,old,new in prepared:
            b.write_bytes(old);done.append((p,b,old));p.write_bytes(new)
    except Exception:
        for p,b,old in done:p.write_bytes(old)
        raise
    return len(prepared)

if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('wayward_dir');args=ap.parse_args()
    print('Wayward CG landscape: patched files =',patch(args.wayward_dir))
