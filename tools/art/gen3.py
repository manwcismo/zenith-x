
import os, time, json
import torch
from diffusers import StableDiffusionXLPipeline
from PIL import Image, ImageDraw

CKPT = r"C:\zenith\sd\models\Stable-diffusion\animagine-xl-3.1.safetensors"
OUT = r"C:\zenith\workspace\art\v2"
os.makedirs(OUT, exist_ok=True)

# 与 spec\character_spec.md 一致
Q = "masterpiece, best quality, very aesthetic"
ID = ("1girl, solo, 21 years old, adult woman, 7.5 head proportions, tall slender, "
      "long black twin tails, red gradient hair tips, red eyes, headphones")
NEG = ("lowres, worst quality, low quality, jpeg artifacts, watermark, blurry, chibi, 4 head proportions, "
       "child, loli, teen, deformed, bad anatomy, bad hands, extra digits, extra limbs, mutated hands, "
       "multiple girls, 3d, realistic")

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

faces = []
for tag, outfit, pose, drone in SETS:
    prompt = "%s, %s, %s, %s, %s" % (Q, ID, outfit, pose, drone)
    t = time.time()
    img = pipe(prompt=prompt, negative_prompt=NEG, width=832, height=1216,
               num_inference_steps=26, guidance_scale=6.0,
               generator=torch.Generator("cuda").manual_seed(777000 + len(faces))).images[0]
    p = os.path.join(OUT, tag + ".png"); img.save(p)
    faces.append((tag, p)); print("OK", tag, round(time.time()-t,1), flush=True)

# 脸部横条（只看脸，检查一致性）
import cv2, numpy as np
casc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
strip = Image.new("RGB", (len(faces)*220, 260+22), (16,16,20))
d = ImageDraw.Draw(strip)
for i, (tag, p) in enumerate(faces):
    im = cv2.imread(p); gray = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    boxes = casc.detectMultiScale(gray, 1.1, 5, minSize=(60,60))
    if len(boxes):
        x,y,w,h = max(boxes, key=lambda b: b[2]*b[3])
        cy0 = max(0, y-int(h*0.55)); cy1 = min(im.shape[0], y+int(h*1.25))
        cx0 = max(0, x-int(w*0.55)); cx1 = min(im.shape[1], x+int(w*1.55))
        crop = Image.open(p).convert("RGB").crop((cx0,cy0,cx1,cy1)).resize((220,260), Image.LANCZOS)
    else:
        crop = Image.open(p).convert("RGB").resize((220,260), Image.LANCZOS)
    strip.paste(crop, (i*220, 0)); d.text((i*220+4, 262), tag[:16], fill=(215,215,215))
strip.save(os.path.join(OUT, "faces_strip.png"))

# 总拼图
TH = 400; COLS = 5
tw = int(TH*832/1216)
rows = (len(faces)+COLS-1)//COLS
sheet = Image.new("RGB", (COLS*(tw+8)+8, rows*(TH+24)+8), (18,18,22))
d2 = ImageDraw.Draw(sheet)
for i, (tag, p) in enumerate(faces):
    im = Image.open(p).convert("RGB").resize((tw, TH), Image.LANCZOS)
    x = 8 + (i % COLS)*(tw+8); y = 8 + (i//COLS)*(TH+24)
    sheet.paste(im, (x,y)); d2.text((x+3, y+TH+5), tag, fill=(215,215,215))
sheet.save(os.path.join(OUT, "sheet.png"))
print("DONE", len(faces), flush=True)
