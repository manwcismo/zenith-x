
import os, time, json
import numpy as np, torch
from diffusers import StableDiffusionXLPipeline
from transformers import CLIPVisionModelWithProjection, CLIPImageProcessor
from PIL import Image, ImageDraw

CKPT = r"C:\zenith\sd\models\Stable-diffusion\animagine-xl-3.1.safetensors"
ENC  = r"C:\zenith\tools\art\ipa_hf\image_encoder"
REF  = r"C:\zenith\workspace\art\spec\ref_identity_white.png"
OUT  = r"C:\zenith\workspace\art\v7"
os.makedirs(OUT, exist_ok=True)

Q = "masterpiece, best quality, very aesthetic"
ID = "1girl, solo, 21 years old, adult woman, 7.5 head proportions, long black twin tails, red eyes, headphones"
NEG = ("lowres, worst quality, low quality, jpeg artifacts, watermark, blurry, chibi, child, loli, teen, "
       "deformed, bad anatomy, bad hands, extra digits, multiple girls, 3d, realistic, "
       "red hair, pink hair, silver hair, blonde hair, brown hair, blue hair, grey hair")
SETS = [
 ("01_hoodie_stand", "black oversized hoodie, shorts, sneakers", "standing, hands in pockets", "black drone, red stripes"),
 ("02_hoodie_sit",   "black oversized hoodie, thighhighs", "sitting on window ledge", "black drone, red accents"),
 ("03_swimsuit_pool","red and black competition swimsuit", "standing at poolside", "red white racing drone"),
 ("04_swimsuit_float","red bikini, straw hat", "lying on pool float", "white drone, red trim"),
 ("05_casual_street","denim jacket, tshirt, pleated skirt", "walking, dynamic angle", "grey drone, blue decals"),
 ("06_casual_cafe",  "cream knit sweater, long skirt", "sitting at cafe table with cup", "white drone, warm lights"),
 ("07_gown_gala",    "black evening gown, long gloves", "elegant standing pose", "gold black drone, pearl glow"),
 ("08_gown_stairs",  "red velvet ball gown, tiara", "descending stairs, looking back", "black drone, gold filigree"),
 ("09_maid_serve",   "black white maid uniform, frilled apron", "curtsy, holding a tray", "white frilled maid drone"),
 ("10_maid_clean",   "short maid dress, apron, gloves", "dusting a shelf", "monochrome maid drone"),
]

enc = CLIPVisionModelWithProjection.from_pretrained(ENC, torch_dtype=torch.float16).to("cuda").eval()
proc = CLIPImageProcessor.from_pretrained(ENC)
def embed(im):
    with torch.no_grad():
        px = proc(images=im.convert("RGB"), return_tensors="pt").pixel_values.to("cuda", dtype=torch.float16)
        return torch.nn.functional.normalize(enc(pixel_values=px).image_embeds, dim=-1)
def band(im):
    w,h = im.size
    return im.crop((int(w*0.18), int(h*0.02), int(w*0.82), int(h*0.31)))
def hair_penalty(im):
    # 头部上缘 25% 的一条：头发应当是低亮度、低饱和
    w,h = im.size
    crop = np.asarray(im.crop((int(w*0.25), int(h*0.03), int(w*0.75), int(h*0.12))).convert("RGB")).astype(np.float32)/255.0
    mx = crop.max(axis=2); mn = crop.min(axis=2)
    sat = float(np.mean(np.where(mx>1e-3,(mx-mn)/np.maximum(mx,1e-3),0)))
    lum = float(np.mean(crop.mean(axis=2)))
    return sat*1.6 + max(0.0, lum-0.45)*2.0

ref_e = embed(band(Image.open(REF)))
pipe = StableDiffusionXLPipeline.from_single_file(CKPT, torch_dtype=torch.float16, use_safetensors=True)
pipe.to("cuda"); pipe.set_progress_bar_config(disable=True)
print("READY", flush=True)

scores = {}
for i,(tag,outfit,pose,drone) in enumerate(SETS):
    p_out = os.path.join(OUT, tag+".png")
    if os.path.exists(p_out):
        print("SKIP", tag, flush=True); continue
    prompt = "%s, %s, %s, %s, %s" % (Q, ID, outfit, pose, drone)
    best = None
    for k in range(2):
        img = pipe(prompt=prompt, negative_prompt=NEG, width=832, height=1216,
                   num_inference_steps=24, guidance_scale=6.0,
                   generator=torch.Generator("cuda").manual_seed(4242 + 11*i + k)).images[0]
        sim = float((embed(band(img)) @ ref_e.T).item())
        pen = hair_penalty(img)
        sc = sim - 0.55*pen
        if best is None or sc > best[0]: best = (sc, sim, pen, img)
    sc, sim, pen, img = best
    img.save(p_out)
    scores[tag] = {"score": round(sc,4), "clip": round(sim,4), "hair_penalty": round(pen,3)}
    print("PICK", tag, round(sc,3), "clip", round(sim,3), "pen", round(pen,3), flush=True)

json.dump(scores, open(os.path.join(OUT,"scores.json"),"w"), ensure_ascii=False, indent=1)
print("DONE", len(scores), flush=True)
