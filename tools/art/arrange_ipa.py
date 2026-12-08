
import os, shutil, subprocess, sys
base = r"C:\zenith\tools\art"
ipa = os.path.join(base, "ipa")
hf = os.path.join(base, "ipa_hf")
os.makedirs(os.path.join(hf, "sdxl_models"), exist_ok=True)
os.makedirs(os.path.join(hf, "models", "image_encoder"), exist_ok=True)
shutil.copy2(os.path.join(ipa, "ip-adapter_sdxl_vit-h.safetensors"), os.path.join(hf, "sdxl_models", "ip-adapter_sdxl_vit-h.safetensors"))
shutil.copy2(os.path.join(ipa, "image_encoder", "model.safetensors"), os.path.join(hf, "models", "image_encoder", "model.safetensors"))
cfg = os.path.join(hf, "models", "image_encoder", "config.json")
if not os.path.exists(cfg):
    subprocess.run(["curl.exe", "-L", "--retry", "5", "-o", cfg,
                    "https://hf-mirror.com/h94/IP-Adapter/resolve/main/models/image_encoder/config.json"], check=False)
print("cfg_exists", os.path.exists(cfg), os.path.getsize(cfg) if os.path.exists(cfg) else 0)
print("enc_MB", round(os.path.getsize(os.path.join(hf,"models","image_encoder","model.safetensors"))/1048576))
print("adapter_MB", round(os.path.getsize(os.path.join(hf,"sdxl_models","ip-adapter_sdxl_vit-h.safetensors"))/1048576))
