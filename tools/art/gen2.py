
import os, sys, time
import torch
from diffusers import StableDiffusionXLPipeline
from PIL import Image, ImageDraw

CKPT = r"C:\zenith\sd\models\Stable-diffusion\animagine-xl-3.1.safetensors"
OUT = r"C:\zenith\workspace\art"
os.makedirs(OUT, exist_ok=True)

NEG = ("lowres, bad anatomy, bad hands, extra digits, worst quality, low quality, jpeg artifacts, "
       "watermark, blurry, deformed, extra limbs, chibi, 3d, multiple girls")
BASE = "masterpiece, best quality, 1girl, solo, full body, black twintails, red eyes, headphones, tall adult woman, anime illustration"

SETS = [
 ("01_hoodie_stand", "black hoodie, shorts, sneakers", "standing, hands in pockets", "black drone with red stripes"),
 ("02_hoodie_sit",   "black hoodie, thighhighs", "sitting on ledge", "black drone with red accents"),
 ("03_swimsuit_pool","red and black competition swimsuit", "standing at poolside, hand on hip", "red white racing drone"),
 ("04_swimsuit_float","red bikini, sun hat", "lying on pool float", "white drone with red trim"),
 ("05_casual_street","denim jacket, white tshirt, pleated skirt", "walking, dynamic angle", "grey drone, blue decals"),
 ("06_casual_cafe",  "cream knit sweater, long skirt", "sitting at cafe table with cup", "white drone, warm lights"),
 ("07_gown_gala",    "black evening gown, red accents, long gloves", "elegant standing pose", "gold black drone, pearl glow"),
 ("08_gown_stairs",  "red velvet ball gown, tiara", "descending marble stairs, looking back", "black drone, gold filigree"),
 ("09_maid_serve",   "black white maid uniform, frilled apron, headdress", "curtsy, holding a tray", "white frilled maid drone"),
 ("10_maid_clean",   "short maid dress, apron, gloves", "dusting a shelf, playful look", "monochrome maid drone"),
]

t0 = time.time()
pipe = StableDiffusionXLPipeline.from_single_file(CKPT, torch_dtype=torch.float16, use_safetensors=True)
pipe.to("cuda")
pipe.set_progress_bar_config(disable=True)
print("PIPE_OK", round(time.time()-t0,1), flush=True)

files = []
for tag, outfit, pose, drone in SETS:
    p = os.path.join(OUT, tag + ".png")
    if os.path.exists(p):
        files.append((tag, p)); print("SKIP", tag, flush=True); continue
    prompt = "%s, %s, %s, %s" % (BASE, outfit, pose, drone)
    t1 = time.time()
    img = pipe(prompt=prompt, negative_prompt=NEG, width=832, height=1216,
               num_inference_steps=24, guidance_scale=5.5,
               generator=torch.Generator("cuda").manual_seed(20261108 + len(files))).images[0]
    img.save(p); files.append((tag, p))
    print("OK", tag, round(time.time()-t1,1), flush=True)

# contact sheet
if files:
    TH = 420; COLS = 5
    rows = (len(files)+COLS-1)//COLS
    tw = int(TH*832/1216)
    sheet = Image.new("RGB", (COLS*(tw+8)+8, rows*(TH+26)+8), (18,18,22))
    d = ImageDraw.Draw(sheet)
    for i, (tag, p) in enumerate(files):
        im = Image.open(p).convert("RGB").resize((tw, TH), Image.LANCZOS)
        x = 8 + (i % COLS)*(tw+8); y = 8 + (i//COLS)*(TH+26)
        sheet.paste(im, (x, y))
        d.text((x+3, y+TH+6), tag, fill=(220,220,220))
    sp = os.path.join(OUT, "sheet.png")
    sheet.save(sp)
    print("SHEET", sp, sheet.size, flush=True)
print("DONE", len(files), flush=True)
