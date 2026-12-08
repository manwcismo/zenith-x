
import os, shutil, json, subprocess
base = r"C:\zenith\tools\art"
hf = os.path.join(base, "ipa_hf")
src_enc = os.path.join(hf, "models", "image_encoder")
dst_enc = os.path.join(hf, "image_encoder")
os.makedirs(dst_enc, exist_ok=True)
for fn in os.listdir(src_enc):
    shutil.copy2(os.path.join(src_enc, fn), os.path.join(dst_enc, fn))
pp = os.path.join(dst_enc, "preprocessor_config.json")
if not os.path.exists(pp):
    subprocess.run(["curl.exe","-L","--retry","3","-s","-o",pp,
        "https://hf-mirror.com/laion/CLIP-ViT-H-14-laion2B-s32B-b79K/resolve/main/preprocessor_config.json"])
if not os.path.exists(pp) or os.path.getsize(pp) < 50:
    json.dump({"crop_size": {"height": 224, "width": 224}, "do_center_crop": True,
               "do_convert_rgb": True, "do_normalize": True, "do_rescale": True,
               "do_resize": True, "image_mean": [0.48145466, 0.4578275, 0.40821073],
               "image_std": [0.26862954, 0.26130258, 0.27577711],
               "resample": 3, "rescale_factor": 0.00392156862745098,
               "size": {"shortest_edge": 224},
               "feature_extractor_type": "CLIPImageProcessor",
               "image_processor_type": "CLIPImageProcessor"},
              open(pp, "w"))
print("ENC_DIR", sorted(os.listdir(dst_enc)))
