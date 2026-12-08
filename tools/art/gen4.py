
import os, time, glob
import torch
from diffusers import StableDiffusionXLPipeline
from PIL import Image, ImageDraw

CKPT = r"C:\zenith\sd\models\Stable-diffusion\animagine-xl-3.1.safetensors"
OUT = r"C:\zenith\workspace\art\v3"
os.makedirs(OUT, exist_ok=True)

Q = "masterpiece, best quality, very aesthetic"
ID = ("1girl, solo, 21 years old, adult woman, 7.5 head proportions, tall slender, "
      "long black twin tails, subtle red tips at the ends of hair, red eyes, headphones")
NEG = ("lowres, worst quality, low quality, jpeg artifacts, watermark, blurry, chibi, 4 head proportions, "
       "child, loli, teen, deformed, bad anatomy, bad hands, extra digits, extra limbs, mutated hands, "
       "multiple girls, 3d, realistic, red hair, pink hair, streaked hair, hair dye, red splashes")

SETS = [
 ("01_hoodie_stand", "black oversized hoodie, black shorts, sneakers", "standing, hands in pockets", "black drone, red accent stripes"),
 ("02_hoodie_sit",   "black oversized hoodie, black thighhighs", "sitting on a window ledge", "black drone, red accents"),
 ("03_swimsuit_pool","red and black competition swimsuit", "standing at poolside, hand on hip", "red white racing drone"),
 ("04_swimsuit_float","red bikini, straw sun hat", "lying on a pool float", "white drone, red trim"),
 ("05_casual_street","denim jacket, white tshirt, pleated skirt, boots", "walking, hand in hair, dynamic angle", "grey drone, denim blue decals"),
 ("06_casual_cafe",  "cream knit sweater, long skirt", "sitting at a cafe table, holding a cup", "white drone, warm accent lights"),
 ("07_gown_gala",    "black evening gown, red accents, long gloves", "elegant standing pose, dramatic lighting", "gold and black drone, pearl glow"),
 ("08_gown_stairs",  "red velvet ball gown, tiara", "descending marble stairs, looking back", "black drone, gold filigree"),
 ("09_maid_serve",   "black and white maid uniform, frilled apron, headdress", "curtsy, holding a tray", "white frilled maid drone"),
 ("10_maid_clean",   "short maid dress, apron, gloves", "dusting a shelf, playful look", "monochrome maid drone"),
]

pipe = StableDiffusionXLPipeline.from_single_file(CKPT, torch_dtype=torch.float16, use_safetensors=True)
pipe.to("cuda"); pipe.set_progress_bar_config(disable=True)
print("PIPE_OK", flush=True)

files = []
for tag, outfit, pose, drone in SETS:
    prompt = "%s, %s, %s, %s, %s" % (Q, ID, outfit, pose, drone)
    t = time.time()
    img = pipe(prompt=prompt, negative_prompt=NEG, width=832, height=1216,
               num_inference_steps=26, guidance_scale=6.0,
               generator=torch.Generator("cuda").manual_seed(313000 + len(files))).images[0]
    p = os.path.join(OUT, tag + ".png"); img.save(p); files.append(p)
    print("OK", tag, round(time.time()-t,1), flush=True)

# sheet + face strip (PIL only)
ref = r"C:\zenith\workspace\art\spec\ref_identity.png"
TH = 260; TW = 220
items = [("REF", ref)] + [(os.path.basename(f)[:-4], f) for f in files]
strip = Image.new("RGB", (len(items)*(TW+6)+6, TH+26), (16,16,20))
d = ImageDraw.Draw(strip)
for i, (tag, p) in enumerate(items):
    im = Image.open(p).convert("RGB"); w,h = im.size
    crop = im.crop((int(w*0.20), int(h*0.02), int(w*0.80), int(h*0.30))).resize((TW,TH), Image.LANCZOS)
    strip.paste(crop, (6+i*(TW+6), 6)); d.text((8+i*(TW+6), TH+9), tag[:16], fill=(215,215,215))
strip.save(os.path.join(OUT,"faces_strip.png"))
TH2 = 400; COLS = 5; tw = int(TH2*832/1216); rows = (len(files)+COLS-1)//COLS
sheet = Image.new("RGB", (COLS*(tw+8)+8, rows*(TH2+24)+8), (18,18,22))
d2 = ImageDraw.Draw(sheet)
for i, p in enumerate(files):
    im = Image.open(p).convert("RGB").resize((tw,TH2), Image.LANCZOS)
    x = 8+(i%COLS)*(tw+8); y = 8+(i//COLS)*(TH2+24)
    sheet.paste(im,(x,y)); d2.text((x+3,y+TH2+5), os.path.basename(p)[:-4][:20], fill=(215,215,215))
sheet.save(os.path.join(OUT,"sheet.png"))
print("DONE", len(files), flush=True)
