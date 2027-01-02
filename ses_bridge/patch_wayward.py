"""Scoped SES CG patch for Wayward v0.1.0; stop service before applying.
Supports upgrades from the previous landscape-only patch and preserves backups.
"""
import argparse
from pathlib import Path

LANDSCAPE={
 'src/comfy/workflows/index.ts':[
  ('  dimensions?: string','  dimensions?: string\n  landscape?: boolean'),
  ('invert: overrides?.dimensions ? true : false,','invert: overrides?.dimensions ? !overrides.landscape : false,')],
 'src/comfy/pictureSize.ts':[
  ('export interface RenderAsked extends SizeAsked {','export interface RenderAsked extends SizeAsked {\n  imageType?: string'),
  ('dimensions: resolveDimensions(asked),','dimensions: resolveDimensions(asked),\n    landscape: asked.imageType === \'ses-cg\',')],
 'src/routes/catalogue.ts':[
  ("capabilities: videoEnabled(config) ? ['video'] : [],","capabilities: videoEnabled(config) ? ['video', 'ses-cg-landscape'] : ['ses-cg-landscape'],")],
}
ART={
 'src/comfy/workflows/index.ts':[
  ('  landscape?: boolean','  landscape?: boolean\n  artLora?: string\n  artLoraStrength?: number'),
  ('  // Speed LoRA. An empty', '''  // SES CG artistic LoRA is independent of the global acceleration LoRA.
  let clipOutput: [string, number] = ['15', 0]
  if (overrides?.artLora) {
    const strength = overrides.artLoraStrength ?? 0.65
    nodes['dgcg_art'] = {
      inputs: { lora_name: overrides.artLora, strength_model: strength, strength_clip: strength,
        model: modelOutput, clip: clipOutput },
      class_type: 'LoraLoader',
    }
    modelOutput = ['dgcg_art', 0]
    clipOutput = ['dgcg_art', 1]
    nodes['522'] = { inputs: { text: textPrompt, clip: clipOutput }, class_type: 'CLIPTextEncode' }
    nodes['1440'] = { inputs: { text: negativePrompt, clip: clipOutput }, class_type: 'CLIPTextEncode' }
  }

  // Speed LoRA. An empty'''),
  ("  if (config.lora) {","  if (config.lora && (!overrides?.landscape || loraStrength !== 0)) {"),
  ("      clip: ['15', 0],\n      vae: ['1407', 2],","      clip: clipOutput,\n      vae: ['1407', 2],")],
 'src/comfy/pictureSize.ts':[
  ('  imageType?: string','  imageType?: string\n  artLora?: string\n  artLoraStrength?: number'),
  ("    landscape: asked.imageType === 'ses-cg',","    landscape: asked.imageType === 'ses-cg',\n    artLora: asked.imageType === 'ses-cg' ? asked.artLora : undefined,\n    artLoraStrength: asked.imageType === 'ses-cg' ? asked.artLoraStrength : undefined,")],
 'src/routes/image.ts':[
  ('  checkpoint?: string','  checkpoint?: string\n  artLora?: string\n  artLoraStrength?: number\n  portraitReference?: string'),
  ("    const imageType = body.imageType ?? 'portrait'", '''    const imageType = body.imageType ?? 'portrait'
    // Only the explicit SES CG request can opt into this independent art chain.
    // Accept filenames, never an arbitrary path, URL or model-selected value.
    const safeLeaf = (v: unknown, extensions: RegExp): v is string =>
      typeof v === 'string' && v.length <= 120 && /^[A-Za-z0-9][A-Za-z0-9 _.-]*$/.test(v) && !v.includes('..') && extensions.test(v)
    let referenceImagePath: string | undefined
    if (imageType === 'ses-cg' && workflow === 'illustrious') {
      if (body.artLora !== undefined && !safeLeaf(body.artLora, /\\.safetensors$/i))
        throw new HttpError(400, 'invalid artistic LoRA filename')
      if (body.artLoraStrength !== undefined && (typeof body.artLoraStrength !== 'number' ||
          !Number.isFinite(body.artLoraStrength) || body.artLoraStrength < 0 || body.artLoraStrength > 1 || !body.artLora))
        throw new HttpError(400, 'invalid artistic LoRA strength')
      if (body.portraitReference !== undefined) {
        if (!safeLeaf(body.portraitReference, /\\.(png|jpe?g|webp)$/i))
          throw new HttpError(400, 'invalid portrait reference filename')
        referenceImagePath = 'ses-cg-references/' + body.portraitReference
      }
    }'''),
  ('      overrides: renderOverrides(body),','      overrides: renderOverrides(body),\n      referenceImagePath,')],
 'src/routes/catalogue.ts':[
  ("capabilities: videoEnabled(config) ? ['video', 'ses-cg-landscape'] : ['ses-cg-landscape'],",
   "capabilities: videoEnabled(config) ? ['video', 'ses-cg-landscape', 'ses-cg-art-v2'] : ['ses-cg-landscape', 'ses-cg-art-v2'],")],
}

def patch(root):
    # Compose both stages in memory, then write; previous v1 backups stay intact.
    prepared=[]
    names=list(dict.fromkeys(list(LANDSCAPE)+list(ART)))
    for name in names:
        p=Path(root)/name
        original=p.read_bytes()
        s=original.decode('utf-8')
        newline='\r\n' if '\r\n' in s else '\n'
        changed=s
        for old,new in LANDSCAPE.get(name,[])+ART.get(name,[]):
            old=old.replace('\n',newline);new=new.replace('\n',newline)
            # Landscape capability line is extended in v2. Both versions count.
            if new in changed or (name.endswith('catalogue.ts') and old== "capabilities: videoEnabled(config) ? ['video'] : []," and 'ses-cg-art-v2' in changed):continue
            if changed.count(old)!=1:raise ValueError('Unexpected version: '+name)
            changed=changed.replace(old,new,1)
        if changed!=s:
            backup=p.with_suffix(p.suffix+'.ses-cg-v2.bak')
            if backup.exists():raise ValueError('Backup already exists: '+name)
            prepared.append((p,backup,original,changed.encode('utf-8')))
    done=[]
    try:
        for p,b,old,new in prepared:
            b.write_bytes(old);done.append((p,b,old));p.write_bytes(new)
    except Exception:
        for p,b,old in done:
            p.write_bytes(old)
            b.unlink()
        raise
    return len(prepared)

if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('wayward_dir');args=ap.parse_args()
    print('Wayward CG art v2: patched files =',patch(args.wayward_dir))
