
from PIL import Image
import os
src = r"C:\Users\owner\AppData\Local\ZENITH-X\data\media\mascot_full_open.png"
out_dir = r"C:\zenith\workspace\art\spec"
im = Image.open(src).convert("RGBA")
bb = im.split()[3].getbbox(); im = im.crop(bb)
W, H = im.size
# 头肩参考（IP-Adapter 用的身份图）
head = im.crop((0, 0, W, int(H*0.46)))
head.save(os.path.join(out_dir, "ref_identity.png"))
# 全身参考
full = Image.new("RGBA", (im.size), (255,255,255,255)); full.paste(im, (0,0), im)
full.convert("RGB").save(os.path.join(out_dir, "ref_full.png"))
print("REF_OK", head.size, full.size)
