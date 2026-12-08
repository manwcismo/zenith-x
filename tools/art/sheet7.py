
import os
from PIL import Image, ImageDraw
OUT = r"C:\zenith\workspace\art\v7"
REF = r"C:\zenith\workspace\art\spec\ref_identity_white.png"
files = sorted([os.path.join(OUT,f) for f in os.listdir(OUT) if f.endswith(".png") and "sheet" not in f and "faces" not in f])
TH=260;TW=220
items=[("REF",REF)]+[(os.path.basename(f)[:-4],f) for f in files]
strip=Image.new("RGB",(len(items)*(TW+6)+6,TH+26),(16,16,20)); d=ImageDraw.Draw(strip)
for i,(t,p) in enumerate(items):
    im=Image.open(p).convert("RGB"); w,h=im.size
    strip.paste(im.crop((int(w*0.18),int(h*0.02),int(w*0.82),int(h*0.31))).resize((TW,TH),Image.LANCZOS),(6+i*(TW+6),6))
    d.text((8+i*(TW+6),TH+9),t[:16],fill=(215,215,215))
strip.save(os.path.join(OUT,"faces_strip.png"))
TH2=400;COLS=5;tw=int(TH2*832/1216);rows=(len(files)+COLS-1)//COLS
sheet=Image.new("RGB",(COLS*(tw+8)+8,rows*(TH2+24)+8),(18,18,22)); d2=ImageDraw.Draw(sheet)
for i,p in enumerate(files):
    im=Image.open(p).convert("RGB").resize((tw,TH2),Image.LANCZOS)
    x=8+(i%COLS)*(tw+8); y=8+(i//COLS)*(TH2+24)
    sheet.paste(im,(x,y)); d2.text((x+3,y+TH2+5),os.path.basename(p)[:-4][:20],fill=(215,215,215))
sheet.save(os.path.join(OUT,"sheet.png"))
print("OK", len(files))
