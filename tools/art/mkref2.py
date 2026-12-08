
from PIL import Image
import os
src = r"C:\Users\adong\AppData\Local\ZENITH-X\data\media\mascot_full_open.png"
out_dir = r"C:\zenith\workspace\art\spec"
im = Image.open(src).convert("RGBA")
bb = im.split()[3].getbbox(); im = im.crop(bb)
W, H = im.size
head = im.crop((0, 0, W, int(H*0.46)))
canvas = Image.new("RGBA", head.size, (255,255,255,255)); canvas.paste(head, (0,0), head)
canvas.convert("RGB").save(os.path.join(out_dir, "ref_identity_white.png"))
print("REF_WHITE_OK", canvas.size)
