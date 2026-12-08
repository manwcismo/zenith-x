
import os, glob, numpy as np, cv2
from PIL import Image

SRC_DIR = r"C:\zenith\workspace\art\v3"          # 已生成的一组（构图/服装已对）
OUT     = r"C:\zenith\workspace\art\v5"
REF_FULL = r"C:\zenith\workspace\art\spec\ref_full.png"
os.makedirs(OUT, exist_ok=True)

try:
    casc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
except Exception:
    casc = None
def biggest(img_bgr, minSize=40):
    if casc is None: return None
    g = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    boxes = casc.detectMultiScale(g, 1.08, 4, minSize=(minSize, minSize))
    if len(boxes) == 0: return None
    return max(boxes, key=lambda b: b[2]*b[3])
def fallback_box(img_bgr):
    h, w = img_bgr.shape[:2]
    bw = int(w*0.30); bh = int(bw*1.12)
    return (int(w*0.5-bw*0.5), int(h*0.055), bw, bh)

# 原版脸（含头发）——先原图上找脸，再按 2.6 倍扩出去
ref = cv2.imread(REF_FULL)
rb = biggest(ref, 40)
print("REF_FACE", rb)
if rb is None:
    raise SystemExit("no ref face")
rx, ry, rw, rh = rb
pad = 1.30
rx0 = int(max(0, rx - rw*pad)); rx1 = int(min(ref.shape[1], rx + rw*(1+pad)))
ry0 = int(max(0, ry - rh*pad*1.05)); ry1 = int(min(ref.shape[0], ry + rh*(1+pad*0.55)))
ref_face = ref[ry0:ry1, rx0:rx1].copy()
ref_face_mask = np.zeros(ref_face.shape[:2], np.uint8)
cv2.ellipse(ref_face_mask, (ref_face.shape[1]//2, int(ref_face.shape[0]*0.52)),
            (int(ref_face.shape[1]*0.48), int(ref_face.shape[0]*0.48)), 0, 0, 360, 255, -1)
ref_face_mask = cv2.GaussianBlur(ref_face_mask, (0,0), ref_face.shape[1]*0.045)

def lab_stats(im, m):
    lab = cv2.cvtColor(im, cv2.COLOR_BGR2LAB).astype(np.float32)
    sel = lab[m > 128]
    return sel.reshape(-1,3).mean(axis=0), sel.reshape(-1,3).std(axis=0) + 1e-3

done, skipped = [], []
for p in sorted(glob.glob(os.path.join(SRC_DIR, "*.png"))):
    tag = os.path.basename(p)[:-4]
    if tag.startswith("sheet") or tag.startswith("faces"): continue
    tgt = cv2.imread(p)
    tb = biggest(tgt) or fallback_box(tgt)
    tx, ty, tw, th = tb
    px, py = 1.30, (1.30*1.05, 1.30*0.55)
    tx0 = int(max(0, tx - tw*px)); tx1 = int(min(tgt.shape[1], tx + tw*(1+px)))
    ty0 = int(max(0, ty - th*py[0])); ty1 = int(min(tgt.shape[0], ty + th*(1+py[1])))
    box_w, box_h = tx1-tx0, ty1-ty0
    face = cv2.resize(ref_face, (box_w, box_h), interpolation=cv2.INTER_LANCZOS4)
    mask = cv2.resize(ref_face_mask, (box_w, box_h), interpolation=cv2.INTER_LINEAR)

    # 颜色对齐：把原版脸往目标图的肤色上贴
    tgt_roi = tgt[ty0:ty1, tx0:tx1]
    m1, s1 = lab_stats(face, mask)
    m2, s2 = lab_stats(tgt_roi, mask)
    face_lab = cv2.cvtColor(face, cv2.COLOR_BGR2LAB).astype(np.float32)
    face_lab = (face_lab - m1) * (s2 / s1) + m2
    face = cv2.cvtColor(np.clip(face_lab, 0, 255).astype(np.uint8), cv2.COLOR_LAB2BGR)

    a = (mask.astype(np.float32) / 255.0)[..., None]
    merged = tgt.copy()
    merged[ty0:ty1, tx0:tx1] = (face.astype(np.float32)*a + tgt_roi.astype(np.float32)*(1-a)).astype(np.uint8)
    outp = os.path.join(OUT, tag + ".png")
    cv2.imwrite(outp, merged)
    done.append(tag); print("PASTE", tag)

# 脸部横条 + 拼图
from PIL import ImageDraw
files = sorted(glob.glob(os.path.join(OUT, "*.png")))
TH=260;TW=220
items=[("REF",REF_FULL)]+[(os.path.basename(f)[:-4],f) for f in files]
strip=Image.new("RGB",(len(items)*(TW+6)+6,TH+26),(16,16,20)); d=ImageDraw.Draw(strip)
for i,(tag,pth) in enumerate(items):
    im=Image.open(pth).convert("RGB"); w,h=im.size
    strip.paste(im.crop((int(w*0.18),int(h*0.02),int(w*0.82),int(h*0.30))).resize((TW,TH),Image.LANCZOS),(6+i*(TW+6),6))
    d.text((8+i*(TW+6),TH+9),tag[:16],fill=(215,215,215))
strip.save(os.path.join(OUT,"faces_strip.png"))
TH2=400;COLS=5;tw=int(TH2*832/1216);rows=(len(files)+COLS-1)//COLS
sheet=Image.new("RGB",(COLS*(tw+8)+8,rows*(TH2+24)+8),(18,18,22)); d2=ImageDraw.Draw(sheet)
for i,pth in enumerate(files):
    im=Image.open(pth).convert("RGB").resize((tw,TH2),Image.LANCZOS)
    x=8+(i%COLS)*(tw+8); y=8+(i//COLS)*(TH2+24)
    sheet.paste(im,(x,y)); d2.text((x+3,y+TH2+5),os.path.basename(pth)[:-4][:20],fill=(215,215,215))
sheet.save(os.path.join(OUT,"sheet.png"))
print("DONE", len(done), "SKIPPED", skipped)
