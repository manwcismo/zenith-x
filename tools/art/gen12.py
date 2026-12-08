
import os, json
import numpy as np, torch
from diffusers import StableDiffusionXLPipeline
from transformers import CLIPVisionModelWithProjection, CLIPImageProcessor
from PIL import Image, ImageDraw

CKPT = r"C:\zenith\sd\models\Stable-diffusion\animagine-xl-3.1.safetensors"
ENC  = r"C:\zenith\tools\art\ipa_hf\image_encoder"
REF  = r"C:\zenith\workspace\art\spec\ref_identity_white.png"
OUT  = r"C:\zenith\workspace\art\v7"

Q = "masterpiece, best quality, very aesthetic"
ID = "1girl, solo, 21 years old, adult woman, 7.5 head proportions, long black twin tails, red eyes, headphones"
NEG = ("lowres, worst quality, low quality, jpeg artifacts, watermark, blurry, chibi, child, loli, teen, "
       "deformed, bad anatomy, bad hands, extra digits, multiple girls, 3d, realistic, "
       "red hair, pink hair, silver hair, blonde hair, brown hair, blue hair, grey hair, white hair")

RETRY = [
 ("09_maid_serve", "black white maid uniform, frilled apron, black hair, dark hair, black twintails", "curtsy, holding a tray", "white frilled maid drone"),
 ("10_maid_clean", "short maid dress, apron, glove, black hair, dark hair, black twintails", "dusting a shelf", "monochrome maid drone"),
]
enc = CLIPVisionModelWithProjection.from_pretrained(ENC, torch_dtype=torch.float16).to("cuda").eval()
proc = CLIPImageProcessor.from_pretrained(ENC)
def embed(im):
    with torch.no_grad():
        px = proc(images=im.convert("RGB"), return_tensors="pt").pixel_values.to("cuda", dtype=torch.float16)
        return torch.nn.functional.normalize(enc(pixel_values=px).image_embeds, dim=-1)
def band(im):
    w,h = im.size; return im.crop((int(w*0.18), int(h*0.02), int(w*0.82), int(h*0.31)))
def hair_pen(im):
    w,h = im.size
    a = np.asarray(im.crop((int(w*0.25), int(h*0.03), int(w*0.75), int(h*0.12))).convert("RGB")).astype(np.float32)/255.0
    mx=a.max(axis=2); mn=a.min(axis=2)
    sat=float(np.mean(np.where(mx>1e-3,(mx-mn)/np.maximum(mx,1e-3),0))); lum=float(np.mean(a.mean(axis=2)))
    return sat*1.6 + max(0.0, lum-0.42)*2.2

ref_e = embed(band(Image.open(REF)))
pipe = StableDiffusionXLPipeline.from_single_file(CKPT, torch_dtype=torch.float16, use_safetensors=True)
pipe.to("cuda"); pipe.set_progress_bar_config(disable=True)
print("READY", flush=True)
res = {}
for i,(tag,outfit,pose,drone) in enumerate(RETRY):
    prompt = "%s, %s, %s, %s, %s" % (Q, ID, outfit, pose, drone)
    best=None
    for k in range(6):
        img = pipe(prompt=prompt, negative_prompt=NEG, width=832, height=1216,
                   num_inference_steps=24, guidance_scale=6.0,
                   generator=torch.Generator("cuda").manual_seed(6100 + 37*i + k)).images[0]
        sim=float((embed(band(img)) @ ref_e.T).item()); pen=hair_pen(img); sc=sim-0.55*pen
        if best is None or sc>best[0]: best=(sc,sim,pen,img)
    sc,sim,pen,img = best
    img.save(os.path.join(OUT, tag+".png"))
    res[tag]={"score":round(sc,3),"clip":round(sim,3),"hair_penalty":round(pen,3)}
    print("RETRY", tag, round(sc,3), round(pen,3), flush=True)
s = json.load(open(os.path.join(OUT,"scores.json")))
s.update(res); json.dump(s, open(os.path.join(OUT,"scores.json"),"w"), ensure_ascii=False, indent=1)
print("DONE", flush=True)
