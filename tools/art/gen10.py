
import os, time, json
import torch
from diffusers import StableDiffusionXLPipeline
from transformers import CLIPVisionModelWithProjection, CLIPImageProcessor
from PIL import Image, ImageDraw

CKPT = r"C:\zenith\sd\models\Stable-diffusion\animagine-xl-3.1.safetensors"
ENC  = r"C:\zenith\tools\art\ipa_hf\image_encoder"
REF  = r"C:\zenith\workspace\art\spec\ref_identity.png"
OUT  = r"C:\zenith\workspace\art\v6"
os.makedirs(OUT, exist_ok=True)

Q = "masterpiece, best quality, very aesthetic"
ID = "1girl, solo, 21 years old, adult woman, 7.5 head proportions, long black twin tails, red eyes, headphones"
NEG = ("lowres, worst quality, low quality, jpeg artifacts, watermark, blurry, chibi, child, loli, teen, "
       "deformed, bad anatomy, bad hands, extra digits, multiple girls, 3d, realistic, red hair, pink hair, silver hair, blonde hair")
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
        e = enc(pixel_values=px).image_embeds
    return torch.nn.functional.normalize(e, dim=-1)

def head_band(im):
    w, h = im.size
    return im.crop((int(w*0.18), int(h*0.02), int(w*0.82), int(h*0.31)))

ref_e = embed(head_band(Image.open(REF)))
pipe = StableDiffusionXLPipeline.from_single_file(CKPT, torch_dtype=torch.float16, use_safetensors=True)
pipe.to("cuda"); pipe.set_progress_bar_config(disable=True)
print("READY", flush=True)

sims = {}
for tag, outfit, pose, drone in SETS:
    prompt = "%s, %s, %s, %s, %s" % (Q, ID, outfit, pose, drone)
    best = None
    for k in range(2):
        img = pipe(prompt=prompt, negative_prompt=NEG, width=832, height=1216,
                   num_inference_steps=24, guidance_scale=6.0,
                   generator=torch.Generator("cuda").manual_seed(90210 + 7*len(sims) + k)).images[0]
        s = float((embed(head_band(img)) @ ref_e.T).item())
        if best is None or s > best[0]:
            best = (s, img, k)
    s, img, k = best
    img.save(os.path.join(OUT, tag + ".png"))
    sims[tag] = {"sim": round(s, 4), "seed_idx": k}
    print("PICK", tag, round(s,4), "seed", k, flush=True)

json.dump(sims, open(os.path.join(OUT,"sims.json"), "w"), ensure_ascii=False, indent=1)

files = sorted([os.path.join(OUT,f) for f in os.listdir(OUT) if f.endswith(".png") and "sheet" not in f and "faces" not in f])
TH=260;TW=220
items=[("REF",REF)]+[(os.path.basename(f)[:-4],f) for f in files]
strip=Image.new("RGB",(len(items)*(TW+6)+6,TH+26),(16,16,20)); d=ImageDraw.Draw(strip)
for i,(t,pth) in enumerate(items):
    im=Image.open(pth).convert("RGB"); w,h=im.size
    strip.paste(im.crop((int(w*0.18),int(h*0.02),int(w*0.82),int(h*0.31))).resize((TW,TH),Image.LANCZOS),(6+i*(TW+6),6))
    d.text((8+i*(TW+6),TH+9),t[:16],fill=(215,215,215))
strip.save(os.path.join(OUT,"faces_strip.png"))
TH2=400;COLS=5;tw=int(TH2*832/1216);rows=(len(files)+COLS-1)//COLS
sheet=Image.new("RGB",(COLS*(tw+8)+8,rows*(TH2+24)+8),(18,18,22)); d2=ImageDraw.Draw(sheet)
for i,pth in enumerate(files):
    im=Image.open(pth).convert("RGB").resize((tw,TH2),Image.LANCZOS)
    x=8+(i%COLS)*(tw+8); y=8+(i//COLS)*(TH2+24)
    sheet.paste(im,(x,y)); d2.text((x+3,y+TH2+5),os.path.basename(pth)[:-4][:20],fill=(215,215,215))
sheet.save(os.path.join(OUT,"sheet.png"))
print("DONE", flush=True)
