
import os, glob
from PIL import Image, ImageDraw
OUT = r"C:\zenith\workspace\art\v2"
ref = r"C:\zenith\workspace\art\spec\ref_identity.png"
files = sorted(glob.glob(os.path.join(OUT, "*.png")))
files = [f for f in files if "sheet" not in f and "faces" not in f]
# 脸部横条：全身图上部约 6%~28% 是头
TH = 260; TW = 220
items = [("REF(原版)", ref)] + [(os.path.basename(f)[:-4], f) for f in files]
strip = Image.new("RGB", (len(items)*(TW+6)+6, TH+24+6), (16,16,20))
d = ImageDraw.Draw(strip)
for i, (tag, p) in enumerate(items):
    im = Image.open(p).convert("RGB")
    w, h = im.size
    crop = im.crop((int(w*0.22), int(h*0.02), int(w*0.78), int(h*0.28))).resize((TW, TH), Image.LANCZOS)
    strip.paste(crop, (6 + i*(TW+6), 6))
    d.text((8 + i*(TW+6), TH+10), tag[:18], fill=(215,215,215))
strip.save(os.path.join(OUT, "faces_strip.png"))
# 总拼图
TH2 = 400; COLS = 5; tw = int(TH2*832/1216)
rows = (len(files)+COLS-1)//COLS
sheet = Image.new("RGB", (COLS*(tw+8)+8, rows*(TH2+24)+8), (18,18,22))
d2 = ImageDraw.Draw(sheet)
for i, p in enumerate(files):
    im = Image.open(p).convert("RGB").resize((tw, TH2), Image.LANCZOS)
    x = 8 + (i % COLS)*(tw+8); y = 8 + (i//COLS)*(TH2+24)
    sheet.paste(im, (x,y)); d2.text((x+3, y+TH2+5), os.path.basename(p)[:-4][:20], fill=(215,215,215))
sheet.save(os.path.join(OUT, "sheet.png"))
print("OK", len(files), sheet.size, strip.size)
