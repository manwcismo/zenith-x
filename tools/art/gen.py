
import os, sys, time, json
import torch
from diffusers import StableDiffusionXLPipeline

CKPT = r"C:\zenith\sd\models\Stable-diffusion\animagine-xl-3.1.safetensors"
OUT = r"C:\zenith\workspace\art"
os.makedirs(OUT, exist_ok=True)

NEG = ("lowres, bad anatomy, bad hands, extra digits, worst quality, low quality, jpeg artifacts, "
       "signature, watermark, blurry, deformed, extra limbs, mutated hands, poorly drawn face, chibi, 3d")

BASE = ("masterpiece, best quality, very aesthetic, absurdres, 1girl, solo, full body, "
        "long black hair, twin tails, red gradient hair tips, red eyes, headphones around neck, "
        "pale skin, tall slender adult woman, mature female, detailed eyes, anime illustration, soft shading")

SETS = [
 ("01_hoodie_stand", "oversized black hoodie, hood down, black shorts, sneakers", "standing, hands in pockets, looking at viewer", "small black drone with red accent stripes hovering beside her"),
 ("02_hoodie_sit", "oversized black hoodie, black thighhighs, sneakers", "sitting on a ledge, one knee up, looking away", "black drone with red accents resting on the ledge"),
 ("03_swimsuit_pool", "black and red competition swimsuit, bare shoulders, wet hair", "standing at poolside, hand on hip, confident smile", "red and white drone with racing stripes hovering above the water"),
 ("04_swimsuit_float", "red bikini, sheer cover-up, sun hat", "lying on a pool float, relaxed, one arm above head", "white drone with red trim casting a shadow on the float"),
 ("05_casual_street", "white t-shirt, denim jacket, pleated skirt, boots", "walking, hand brushing hair, dynamic angle", "grey drone with denim-blue decals following her"),
 ("06_casual_cafe", "cream knit sweater, long skirt, boots", "sitting at a cafe table, holding a cup, gentle smile", "small matte white drone with warm accent lights on the table"),
 ("07_gown_gala", "elegant black evening gown, red accents, long gloves, pearl earrings", "standing elegantly, one hand on chest, dramatic lighting", "gold and black drone with pearl white glow hovering nearby"),
 ("08_gown_stairs", "red velvet ball gown, off-shoulder, tiara", "descending marble stairs, long train flowing, looking back", "black drone with gold filigree escorting her"),
 ("09_maid_serve", "black and white maid uniform, frilled apron, white headdress, thighhighs", "holding a tray, curtsy pose, polite smile", "small maid themed drone with white frill pattern"),
 ("10_maid_clean", "short maid dress, apron, cleaning gloves", "dusting a shelf, leaning forward slightly, playful look", "compact drone with monochrome maid livery"),
]

n = int(sys.argv[1]) if len(sys.argv) > 1 else 1
t0 = time.time()
pipe = StableDiffusionXLPipeline.from_single_file(CKPT, torch_dtype=torch.float16, use_safetensors=True)
pipe.to("cuda")
pipe.set_progress_bar_config(disable=True)
print("PIPE_OK", round(time.time()-t0, 1), "s")

done = []
for tag, outfit, pose, drone in SETS[:n]:
    prompt = "%s, %s, %s, %s" % (BASE, outfit, pose, drone)
    t1 = time.time()
    img = pipe(prompt=prompt, negative_prompt=NEG, width=832, height=1216,
               num_inference_steps=28, guidance_scale=5.5, generator=torch.Generator("cuda").manual_seed(20261108 + len(done))).images[0]
    p = os.path.join(OUT, tag + ".png")
    img.save(p)
    done.append(tag)
    print("OK", tag, round(time.time()-t1, 1), "s")
print("DONE", len(done))
